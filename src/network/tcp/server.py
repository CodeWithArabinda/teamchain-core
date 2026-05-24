"""
TCP P2P server.

NETWORK LAYER (TRANSPORT ONLY):
- Accepts inbound TCP connections
- Performs handshake before message exchange
- Reads framed messages
- Decodes and dispatches messages

RULES:
- NO consensus logic
- NO state mutation authority
- NO protocol validation beyond framing/size
"""

import socket
import threading
from typing import Optional

from network.protocol.codecs import decode_message, encode_message, MAX_MESSAGE_SIZE
from network.protocol.messages import Message, MSG_HELLO
from network.protocol.handlers import ProtocolHandlers
from network.protocol.handshake import (
    HelloMessage,
    encode_hello,
    decode_hello,
    validate_handshake,
)
from network.peer import Peer
from network.peer_manager import PeerManager

from teamchain_shared.constants import PROTOCOL_VERSION, CHAIN_ID


class TCPServer:
    """
    Simple TCP-based P2P server with handshake.
    """

    def __init__(
        self,
        node,
        peer_manager: PeerManager,
        host: str = "127.0.0.1",
        port: int = 9000,
    ):
        self._node = node
        self._peer_manager = peer_manager
        self._host = host
        self._port = port

        self._handlers = ProtocolHandlers(node)

        self._running = False
        self._sock: Optional[socket.socket] = None

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def start(self) -> None:
        self._running = True

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self._host, self._port))
        sock.listen()

        self._sock = sock

        while self._running:
            try:
                conn, addr = sock.accept()
            except OSError:
                break

            thread = threading.Thread(
                target=self._handle_connection,
                args=(conn, addr),
                daemon=True,
            )
            thread.start()

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Connection Handling (with Handshake)
    # -----------------------------------------------------------------

    def _handle_connection(self, conn: socket.socket, addr) -> None:
        host, port = addr
        peer_id = f"{host}:{port}"

        peer = Peer(
            peer_id=peer_id,
            address=peer_id,
            connected_at=0,
            last_seen=0,
        )

        if not self._peer_manager.add_peer(peer):
            conn.close()
            return

        try:
            with conn:
                # ─── Step 1: Send our HELLO ───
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

                # ─── Step 2: Wait for peer's HELLO ───
                buffer = b""
                handshake_done = False

                while not handshake_done:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return  # peer disconnected

                    buffer += chunk
                    if len(buffer) > MAX_MESSAGE_SIZE:
                        self._peer_manager.report_failure(peer_id)
                        return

                    if b"\n" not in buffer:
                        continue

                    line, buffer = buffer.split(b"\n", 1)

                    try:
                        msg = decode_message(line)
                    except Exception:
                        self._peer_manager.report_failure(peer_id)
                        return

                    # First message MUST be HELLO
                    if msg.type != MSG_HELLO:
                        self._peer_manager.report_failure(peer_id)
                        return

                    remote_hello = decode_hello(msg.payload)
                    if remote_hello is None:
                        self._peer_manager.report_failure(peer_id)
                        return

                    result = validate_handshake(
                        local_chain_id=CHAIN_ID,
                        local_version=PROTOCOL_VERSION,
                        remote=remote_hello,
                    )

                    if not result.accepted:
                        if result.ban:
                            self._peer_manager.report_failure(peer_id)
                        return

                    # Update peer agent info
                    peer.agent = remote_hello.agent
                    handshake_done = True

                # ─── Step 3: Regular message processing ───
                while self._running:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break

                    buffer += chunk

                    if len(buffer) > MAX_MESSAGE_SIZE:
                        self._peer_manager.report_failure(peer_id)
                        return

                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        try:
                            msg = decode_message(line)
                            self._handlers.handle(msg, peer_id=peer_id)
                        except Exception:
                            self._peer_manager.report_failure(peer_id)
                            return
        finally:
            self._peer_manager.remove_peer(peer_id)

