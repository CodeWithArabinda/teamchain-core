"""
Connection manager — orchestrates all peer connections.

NETWORK LAYER (TRANSPORT ONLY):
- Manages inbound (TCPServer) and outbound (dialer) connections
- Maintains persistent PeerConnection objects
- Provides broadcast interface for blocks and transactions
- Heartbeat monitoring

RULES:
- NO consensus logic
- NO state mutation authority
- NO protocol validation
"""

import socket
import threading
import time
import logging
from typing import Dict, Optional

from network.peer import Peer
from network.peer_manager import PeerManager
from network.peer_connection import PeerConnection
from network.discovery import DiscoveryService
from network.protocol.codecs import (
    encode_message,
    decode_message,
    MAX_MESSAGE_SIZE,
)
from network.protocol.messages import (
    Message,
    MSG_HELLO,
    MSG_NEW_BLOCK,
    MSG_NEW_TX,
    MSG_STATUS,
)
from network.protocol.handshake import (
    HelloMessage,
    encode_hello,
    decode_hello,
    validate_handshake,
)
from network.security.rate_limit import RateLimiter
from network.gossip.seen_set import SeenSet

from teamchain_shared.constants import PROTOCOL_VERSION, CHAIN_ID
from consensus.pos import compute_block_hash
from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.encoding import encode_unsigned_transaction, encode_full_transaction
from teamchain_shared.crypto.hash import hash_bytes

logger = logging.getLogger(__name__)


class ConnectionManager:
    """
    Manages all peer connections (inbound + outbound).

    Responsibilities:
    - Start TCP server for inbound connections
    - Dial outbound peers from discovery service
    - Maintain target peer count
    - Provide broadcast interface
    - Heartbeat monitoring
    """

    TARGET_PEERS = 8
    MAX_PEERS = 25
    HANDSHAKE_TIMEOUT = 10.0  # seconds
    DIAL_INTERVAL = 10   # seconds between outbound dial cycles
    HEARTBEAT_CHECK = 30  # seconds between heartbeat checks

    def __init__(
        self,
        node,
        peer_manager: PeerManager,
        discovery: DiscoveryService,
        on_message,
        host: str = "0.0.0.0",
        port: int = 9000,
    ):
        self._node = node
        self._pm = peer_manager
        self._discovery = discovery
        self._on_message = on_message
        self._host = host
        self._port = port

        # Active persistent connections: peer_id → PeerConnection
        self._connections: Dict[str, PeerConnection] = {}
        self._conn_lock = threading.Lock()

        # Retry tracker for outbound connections: addr → {"fail_count": 0, "next_try": 0}
        self._retry_tracker: Dict[str, dict] = {}

        # Deduplication sets for gossip
        self.seen_blocks = SeenSet(max_size=10_000)
        self.seen_txs = SeenSet(max_size=50_000)

        # Rate limiters
        self._global_limiter = RateLimiter(limit=200, window_seconds=60)
        self._block_limiter = RateLimiter(limit=10, window_seconds=60)
        self._tx_limiter = RateLimiter(limit=100, window_seconds=60)

        # TCP listener
        self._server_sock: Optional[socket.socket] = None
        self._running = False

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def start(self) -> None:
        """Start TCP server, outbound dialer, and heartbeat checker."""

        self._running = True

        # TCP listener thread
        threading.Thread(
            target=self._accept_loop,
            name="tcp-accept",
            daemon=True,
        ).start()

        # Outbound dialer thread (with exponential backoff)
        threading.Thread(
            target=self._dial_loop,
            name="outbound-dialer",
            daemon=True,
        ).start()

        # Heartbeat checker thread
        threading.Thread(
            target=self._heartbeat_loop,
            name="heartbeat",
            daemon=True,
        ).start()

        logger.info(f"P2P networking started on {self._host}:{self._port}")

    def stop(self) -> None:
        """Stop all connections and threads."""

        self._running = False

        # Close server socket
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass

        # Close all peer connections
        with self._conn_lock:
            for conn in self._connections.values():
                conn.stop()
            self._connections.clear()

    # -----------------------------------------------------------------
    # Connection Count
    # -----------------------------------------------------------------

    @property
    def peer_count(self) -> int:
        with self._conn_lock:
            return len(self._connections)

    def get_peer_ids(self) -> list:
        with self._conn_lock:
            return list(self._connections.keys())

    # -----------------------------------------------------------------
    # TCP Accept Loop (inbound)
    # -----------------------------------------------------------------

    def _accept_loop(self) -> None:
        """
        Listen for inbound TCP connections.

        FIX 4: Handshake is performed in a SHORT-LIVED thread with a
        strict timeout before any persistent threads are allocated.
        A semaphore caps concurrent handshakes to prevent thread-bomb DoS.
        """

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(2.0)

        try:
            sock.bind((self._host, self._port))
            sock.listen(10)
        except OSError as e:
            logger.error(f"Failed to bind P2P port {self._port}: {e}")
            return

        self._server_sock = sock
        print(f"[P2P] Listening on {self._host}:{self._port}")

        # Limit concurrent handshake threads to prevent resource exhaustion
        self._handshake_semaphore = threading.Semaphore(self.MAX_PEERS)

        while self._running:
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            # Reject immediately if at max peers
            if self.peer_count >= self.MAX_PEERS:
                conn.close()
                continue

            # FIX 4: Acquire semaphore non-blocking — reject if too many
            # concurrent handshakes are in progress
            if not self._handshake_semaphore.acquire(blocking=False):
                conn.close()
                continue

            threading.Thread(
                target=self._handle_inbound_guarded,
                args=(conn, addr),
                daemon=True,
            ).start()

    def _handle_inbound_guarded(self, conn: socket.socket, addr) -> None:
        """Wrapper that always releases the handshake semaphore."""
        try:
            self._handle_inbound(conn, addr)
        finally:
            self._handshake_semaphore.release()

    def _handle_inbound(self, conn: socket.socket, addr) -> None:
        """Handle a new inbound connection: handshake → register."""

        host, port = addr
        peer_id = f"{host}:{port}"

        if self._pm.is_banned(peer_id):
            conn.close()
            return

        try:
            conn.settimeout(5.0)

            # Send our HELLO
            local_hello = HelloMessage(
                chain_id=CHAIN_ID,
                version=PROTOCOL_VERSION,
                height=self._node.chain.height,
            )
            hello_msg = Message(
                type=MSG_HELLO,
                payload=encode_hello(local_hello),
            )
            conn.sendall(encode_message(hello_msg))

            # Read peer's HELLO (with total timeout to prevent slow-loris DoS)
            start_time = time.time()
            buffer = b""
            while b"\n" not in buffer:
                if time.time() - start_time > self.HANDSHAKE_TIMEOUT:
                    conn.close()
                    return
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close()
                    return
                buffer += chunk
                if len(buffer) > MAX_MESSAGE_SIZE:
                    conn.close()
                    return

            line, remainder = buffer.split(b"\n", 1)

            try:
                msg = decode_message(line)
            except Exception:
                self._pm.report_failure(peer_id)
                conn.close()
                return

            if msg.type != MSG_HELLO:
                self._pm.report_failure(peer_id)
                conn.close()
                return

            remote_hello = decode_hello(msg.payload)
            if remote_hello is None:
                self._pm.report_failure(peer_id)
                conn.close()
                return

            result = validate_handshake(
                local_chain_id=CHAIN_ID,
                local_version=PROTOCOL_VERSION,
                remote=remote_hello,
            )

            if not result.accepted:
                if result.ban:
                    self._pm.report_failure(peer_id)
                conn.close()
                return

            # Handshake succeeded — re-check peer count (another peer
            # may have connected during our handshake)
            if self.peer_count >= self.MAX_PEERS:
                conn.close()
                return

            # Register persistent connection (spawns reader/writer threads)
            self._register_connection(peer_id, conn, remote_hello)

            # Send STATUS
            self._send_status(peer_id)

            print(f"[P2P] Inbound peer connected: {peer_id} (height={remote_hello.height})")

        except Exception as e:
            logger.warning(f"Inbound handshake failed from {peer_id}: {e}")
            try:
                conn.close()
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Outbound Dialer Loop
    # -----------------------------------------------------------------

    def _dial_loop(self) -> None:
        """
        Main outbound connection logic with exponential backoff.
        Maintains target peer count without spamming unreachable nodes.
        """

        # Wait for local server and system to warm up
        time.sleep(3)

        while self._running:
            try:
                current_peers = self.peer_count
                if current_peers < self.TARGET_PEERS:
                    now = time.time()
                    
                    # Get potential peers from discovery service (static seeds + local fallbacks)
                    for addr in self._discovery.discover():
                        if not self._running:
                            break

                        # 1. Skip if already connected or we are targeting ourselves
                        if addr == f"{self._host}:{self._port}": continue
                        
                        with self._conn_lock:
                            if addr in self._connections: continue

                        # 2. Skip if banned by PeerManager/BanManager
                        if self._pm.is_banned(addr): continue

                        # 3. Apply Exponential Backoff (Anti-Spam)
                        retry_info = self._retry_tracker.get(addr, {"fail_count": 0, "next_try": 0})
                        if now < retry_info["next_try"]:
                            continue

                        # 4. Attempt connection with 5s timeout
                        success = self._try_connect(addr)
                        
                        if success:
                            # Reset backoff on successful connection
                            self._retry_tracker.pop(addr, None)
                        else:
                            # Connection failed — calculate next retry delay (2^count * interval, max 1h)
                            fail_count = retry_info["fail_count"] + 1
                            delay = min(3600, (2 ** fail_count) * self.DIAL_INTERVAL)
                            self._retry_tracker[addr] = {
                                "fail_count": fail_count,
                                "next_try": now + delay
                            }

                        # Check if we reached target after each attempt
                        if self.peer_count >= self.TARGET_PEERS:
                            break

            except Exception as e:
                logger.error(f"P2P dialer exception: {e}")

            time.sleep(self.DIAL_INTERVAL)

    def _try_connect(self, addr: str) -> bool:
        """Attempt outbound connection to a peer address."""

        try:
            host, port_str = addr.rsplit(":", 1)
            port = int(port_str)
        except (ValueError, IndexError):
            return False

        try:
            # 5s connection timeout (stops getaddrinfo/connect stalls)
            sock = socket.create_connection((host, port), timeout=5.0)
            sock.settimeout(5.0)

            # Handshake phase... (rest of logic unchanged)

            # Send our HELLO
            local_hello = HelloMessage(
                chain_id=CHAIN_ID,
                version=PROTOCOL_VERSION,
                height=self._node.chain.height,
            )
            hello_msg = Message(
                type=MSG_HELLO,
                payload=encode_hello(local_hello),
            )
            sock.sendall(encode_message(hello_msg))

            # Read server's HELLO
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(4096)
                if not chunk:
                    sock.close()
                    return False
                buffer += chunk
                if len(buffer) > MAX_MESSAGE_SIZE:
                    sock.close()
                    return False

            line, _ = buffer.split(b"\n", 1)
            resp = decode_message(line)

            if resp.type != MSG_HELLO:
                sock.close()
                return False

            remote_hello = decode_hello(resp.payload)
            if remote_hello is None:
                sock.close()
                return False

            result = validate_handshake(
                local_chain_id=CHAIN_ID,
                local_version=PROTOCOL_VERSION,
                remote=remote_hello,
            )

            if not result.accepted:
                sock.close()
                return False

            # Register persistent connection
            self._register_connection(addr, sock, remote_hello)

            # Send STATUS
            self._send_status(addr)

            print(f"[P2P] Outbound peer connected: {addr} (height={remote_hello.height})")

            # Trigger sync if remote is ahead
            if remote_hello.height > self._node.chain.height:
                if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
                    threading.Thread(
                        target=self._node.chain_manager.sync_from_peer,
                        args=(addr, remote_hello.height),
                        daemon=True,
                    ).start()

            return True

        except socket.gaierror:
            # DNS resolution failed - suppress noise
            return False
        except socket.timeout:
            # connection timeout - suppress noise
            return False
        except Exception as e:
            logger.debug(f"Outbound connection to {addr} failed: {e}")
            return False

    # -----------------------------------------------------------------
    # Connection Registration
    # -----------------------------------------------------------------

    def _register_connection(
        self,
        peer_id: str,
        sock: socket.socket,
        remote_hello: HelloMessage,
    ) -> None:
        """Create and register a persistent PeerConnection."""

        peer = Peer(
            peer_id=peer_id,
            address=peer_id,
            connected_at=int(time.time()),
            last_seen=int(time.time()),
            agent=remote_hello.agent if hasattr(remote_hello, 'agent') else None,
        )

        self._pm.add_peer(peer)

        pc = PeerConnection(
            sock=sock,
            peer_id=peer_id,
            on_message=self._handle_peer_message,
            on_disconnect=self._handle_disconnect,
        )

        with self._conn_lock:
            # Close existing connection to same peer if any
            old = self._connections.pop(peer_id, None)
            if old:
                old.stop()
            self._connections[peer_id] = pc

        pc.start()

    def _handle_peer_message(self, msg: Message, peer_id: str) -> None:
        """Route a peer message through rate limiting then to the handler."""

        now = int(time.time())

        # Global rate limit
        if not self._global_limiter.allow(peer_id, now):
            self._pm.report_failure(peer_id)
            return

        # Per-type rate limit
        if msg.type in (MSG_NEW_BLOCK, "BLOCK"):
            if not self._block_limiter.allow(peer_id, now):
                return

        if msg.type in (MSG_NEW_TX, "TX"):
            if not self._tx_limiter.allow(peer_id, now):
                return

        # Dispatch to the external handler
        try:
            self._on_message(msg, peer_id)
        except Exception as e:
            logger.error(f"Message handler error from {peer_id}: {e}")

    def _handle_disconnect(self, peer_id: str) -> None:
        """Handle peer disconnection."""

        with self._conn_lock:
            self._connections.pop(peer_id, None)

        self._pm.remove_peer(peer_id)
        print(f"[P2P] Peer disconnected: {peer_id}")

    # -----------------------------------------------------------------
    # Heartbeat Loop
    # -----------------------------------------------------------------

    def _heartbeat_loop(self) -> None:
        """Periodically PING all peers and disconnect timed-out ones."""

        while self._running:
            time.sleep(self.HEARTBEAT_CHECK)

            with self._conn_lock:
                peers = list(self._connections.items())

            for pid, conn in peers:
                if conn.check_timeout():
                    logger.info(f"Peer {pid} timed out, disconnecting")
                    conn.stop()
                else:
                    conn.send_ping()

    # -----------------------------------------------------------------
    # Send Helpers
    # -----------------------------------------------------------------

    def _send_status(self, peer_id: str) -> None:
        """Send a STATUS message to a specific peer."""

        status_msg = Message(
            type=MSG_STATUS,
            payload={
                "height": self._node.chain.height,
                "head_hash": self._node.chain.head_hash.hex(),
            },
        )
        self.send_to(peer_id, status_msg)

    def send_to(self, peer_id: str, message: Message) -> bool:
        """Send a message to a specific peer."""

        with self._conn_lock:
            conn = self._connections.get(peer_id)

        if conn and conn.is_alive:
            return conn.send(message)
        return False

    # -----------------------------------------------------------------
    # Broadcast
    # -----------------------------------------------------------------

    def broadcast(self, message: Message, exclude: Optional[str] = None) -> int:
        """
        Broadcast a message to all connected peers.

        Returns the number of peers the message was sent to.
        """

        with self._conn_lock:
            peers = list(self._connections.items())

        count = 0
        for pid, conn in peers:
            if pid != exclude and conn.is_alive:
                if conn.send(message):
                    count += 1

        return count

    def broadcast_block(self, block: Block, exclude_peer: Optional[str] = None) -> None:
        """Broadcast a block to all peers (with deduplication)."""

        block_hash = compute_block_hash(block.header)

        # Mark as seen (don't re-broadcast if we see it again)
        self.seen_blocks.add(block_hash)

        block_data = encode_block(block)

        msg = Message(
            type=MSG_NEW_BLOCK,
            payload={
                "block_hash": block_hash.hex(),
                "block_data": block_data.hex(),
                "height": block.header.height,
            },
        )

        sent = self.broadcast(msg, exclude=exclude_peer)
        if sent > 0:
            logger.debug(f"Broadcast block {block.header.height} to {sent} peers")

    def broadcast_tx(self, tx, exclude_peer: Optional[str] = None) -> None:
        """Broadcast a transaction to all peers (with deduplication)."""

        tx_hash = hash_bytes(encode_unsigned_transaction(tx))

        # Mark as seen
        self.seen_txs.add(tx_hash)

        tx_data = encode_full_transaction(tx)

        msg = Message(
            type=MSG_NEW_TX,
            payload={
                "tx_hash": tx_hash.hex(),
                "tx_data": tx_data.hex(),
            },
        )

        self.broadcast(msg, exclude=exclude_peer)

    # -----------------------------------------------------------------
    # Block Request
    # -----------------------------------------------------------------

    def request_block_by_height(self, peer_id: str, height: int) -> bool:
        """Send a GET_BLOCK request for a specific height."""

        from network.protocol.messages import MSG_GET_BLOCK

        msg = Message(
            type=MSG_GET_BLOCK,
            payload={
                "by": "height",
                "height": height,
            },
        )
        return self.send_to(peer_id, msg)

    def request_block_by_hash(self, peer_id: str, block_hash: bytes) -> bool:
        """Send a GET_BLOCK request for a specific hash."""

        from network.protocol.messages import MSG_GET_BLOCK

        msg = Message(
            type=MSG_GET_BLOCK,
            payload={
                "by": "hash",
                "hash": block_hash.hex(),
            },
        )
        return self.send_to(peer_id, msg)
