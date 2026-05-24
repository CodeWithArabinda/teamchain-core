"""
Persistent bidirectional peer connection.

NETWORK LAYER (TRANSPORT ONLY):
- Wraps a TCP socket with read/write threads
- Thread-safe send queue
- Heartbeat (PING/PONG) support
- Decodes inbound messages and dispatches to handlers

RULES:
- NO consensus logic
- NO state mutation authority
- NO protocol validation beyond framing/size
"""

import socket
import queue
import threading
import time
import logging
from typing import Optional, Callable

from network.protocol.codecs import encode_message, decode_message, MAX_MESSAGE_SIZE
from network.protocol.messages import Message, MSG_PING, MSG_PONG

logger = logging.getLogger(__name__)


class PeerConnection:
    """
    Persistent bidirectional TCP connection to a single peer.

    Lifecycle:
        1. Created after successful handshake
        2. start() spawns reader + writer threads
        3. send(msg) enqueues for async transmission
        4. stop() terminates both threads
    """

    SEND_QUEUE_MAX = 1000
    HEARTBEAT_INTERVAL = 30   # seconds
    HEARTBEAT_TIMEOUT = 10    # seconds

    def __init__(
        self,
        sock: socket.socket,
        peer_id: str,
        on_message: Callable[[Message, str], None],
        on_disconnect: Callable[[str], None],
    ):
        self._sock = sock
        self._peer_id = peer_id
        self._on_message = on_message
        self._on_disconnect = on_disconnect

        self._send_queue: queue.Queue = queue.Queue(maxsize=self.SEND_QUEUE_MAX)
        self._running = False
        self._reader_thread: Optional[threading.Thread] = None
        self._writer_thread: Optional[threading.Thread] = None
        self._last_pong = time.time()

    # -----------------------------------------------------------------
    # Properties
    # -----------------------------------------------------------------

    @property
    def peer_id(self) -> str:
        return self._peer_id

    @property
    def is_alive(self) -> bool:
        return self._running

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def start(self) -> None:
        """Start reader and writer threads."""

        self._running = True
        self._last_pong = time.time()

        self._reader_thread = threading.Thread(
            target=self._read_loop,
            name=f"peer-reader-{self._peer_id}",
            daemon=True,
        )
        self._writer_thread = threading.Thread(
            target=self._write_loop,
            name=f"peer-writer-{self._peer_id}",
            daemon=True,
        )

        self._reader_thread.start()
        self._writer_thread.start()

    def stop(self) -> None:
        """Gracefully stop the connection."""

        if not self._running:
            return

        logger.info(f"Stopping PeerConnection for {self._peer_id}")
        self._running = False

        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

        try:
            self._sock.close()
        except OSError:
            pass

    # -----------------------------------------------------------------
    # Send
    # -----------------------------------------------------------------

    def send(self, message: Message) -> bool:
        """
        Enqueue a message for async transmission.

        Returns False if the queue is full (peer is slow).
        """

        if not self._running:
            return False

        try:
            self._send_queue.put_nowait(message)
            return True
        except queue.Full:
            logger.warning(f"Send queue full for peer {self._peer_id}, dropping message")
            return False

    # -----------------------------------------------------------------
    # Heartbeat
    # -----------------------------------------------------------------

    def send_ping(self) -> None:
        """Send a PING to check liveness."""

        nonce = int(time.time() * 1000) & 0xFFFFFFFF
        self.send(Message(type=MSG_PING, payload={"nonce": nonce}))

    def check_timeout(self) -> bool:
        """
        Check if the peer has timed out (no PONG received).

        Returns True if the peer should be disconnected.
        """

        elapsed = time.time() - self._last_pong
        return elapsed > (self.HEARTBEAT_INTERVAL + self.HEARTBEAT_TIMEOUT)

    # -----------------------------------------------------------------
    # Read Loop (background thread)
    # -----------------------------------------------------------------

    def _read_loop(self) -> None:
        """Continuously read and dispatch messages from the peer."""

        buffer = b""

        while self._running:
            try:
                self._sock.settimeout(5.0)
                chunk = self._sock.recv(4096)

                if not chunk:
                    logger.info(f"Peer {self._peer_id} closed connection (EOF)")
                    break  # peer disconnected

                buffer += chunk

                # Enforce max buffer size
                if len(buffer) > MAX_MESSAGE_SIZE * 2:
                    logger.warning(f"Buffer overflow from peer {self._peer_id}")
                    break

                # Process all complete messages
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)

                    try:
                        msg = decode_message(line)
                    except Exception as e:
                        logger.warning(f"Malformed message from {self._peer_id}: {e}")
                        continue

                    # Handle PONG internally
                    if msg.type == MSG_PONG:
                        self._last_pong = time.time()
                        continue

                    # Handle PING internally
                    if msg.type == MSG_PING:
                        nonce = msg.payload.get("nonce", 0)
                        self.send(Message(type=MSG_PONG, payload={"nonce": nonce}))
                        continue

                    # Dispatch to handler
                    try:
                        self._on_message(msg, self._peer_id)
                    except Exception as e:
                        logger.error(f"Handler error for {self._peer_id}: {e}")

            except socket.timeout:
                continue
            except OSError:
                break
            except Exception as e:
                logger.error(f"Read error from {self._peer_id}: {e}")
                break

        self._running = False
        self._on_disconnect(self._peer_id)

    # -----------------------------------------------------------------
    # Write Loop (background thread)
    # -----------------------------------------------------------------

    def _write_loop(self) -> None:
        """Continuously drain the send queue and transmit."""

        while self._running:
            try:
                msg = self._send_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                data = encode_message(msg)
                self._sock.sendall(data)
            except Exception as e:
                logger.error(f"Write error to {self._peer_id}: {e}")
                break

        self._running = False
