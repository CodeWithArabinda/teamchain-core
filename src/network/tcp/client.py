"""
TCP client utilities.

NETWORK LAYER (TRANSPORT ONLY):
- Outbound message sending with handshake
- Best-effort delivery

RULES:
- NO decoding of non-handshake messages
- NO validation
- NO protocol logic
- NO node references (except for handshake params)
"""

import socket
from typing import Optional

from network.protocol.codecs import encode_message, decode_message, MAX_MESSAGE_SIZE
from network.protocol.messages import Message, MSG_HELLO
from network.protocol.handshake import (
    HelloMessage,
    encode_hello,
    decode_hello,
    validate_handshake,
)
from teamchain_shared.constants import PROTOCOL_VERSION, CHAIN_ID


CONNECT_TIMEOUT = 2.0
SEND_TIMEOUT = 2.0
RECV_TIMEOUT = 3.0


class TCPClient:
    """
    Stateless TCP client for outbound messages with handshake.
    """

    @staticmethod
    def send_message(
        host: str,
        port: int,
        message: Message,
        local_height: int = 0,
    ) -> bool:
        """
        Send a Message to a peer, performing handshake first.

        Flow:
        1. Connect
        2. Send HELLO
        3. Read server's HELLO
        4. Validate handshake
        5. Send actual message

        Returns True on success, False on failure.
        """

        try:
            with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT) as sock:
                sock.settimeout(SEND_TIMEOUT)

                # ─── Step 1: Send our HELLO ───
                local_hello = HelloMessage(
                    chain_id=CHAIN_ID,
                    version=PROTOCOL_VERSION,
                    height=local_height,
                )
                hello_msg = Message(
                    type=MSG_HELLO,
                    payload=encode_hello(local_hello),
                )
                sock.sendall(encode_message(hello_msg))

                # ─── Step 2: Read server's HELLO ───
                sock.settimeout(RECV_TIMEOUT)
                buffer = b""
                while b"\n" not in buffer:
                    chunk = sock.recv(4096)
                    if not chunk:
                        return False
                    buffer += chunk
                    if len(buffer) > MAX_MESSAGE_SIZE:
                        return False

                line, _ = buffer.split(b"\n", 1)
                resp = decode_message(line)

                if resp.type != MSG_HELLO:
                    return False

                remote_hello = decode_hello(resp.payload)
                if remote_hello is None:
                    return False

                result = validate_handshake(
                    local_chain_id=CHAIN_ID,
                    local_version=PROTOCOL_VERSION,
                    remote=remote_hello,
                )

                if not result.accepted:
                    return False

                # ─── Step 3: Send actual message ───
                sock.settimeout(SEND_TIMEOUT)
                sock.sendall(encode_message(message))

            return True

        except Exception:
            return False

