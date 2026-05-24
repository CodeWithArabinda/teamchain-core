"""
Network message encoding / decoding.

NETWORK LAYER (TRANSPORT ONLY):
- Deterministic wire encoding
- Defensive decoding
- No protocol logic

RULES:
- NO sockets
- NO node references
- NO validation of blocks/txs
"""

import json
from typing import Any, Dict, Union

from network.protocol.messages import Message


# ---------------------------------------------------------------------
# Wire Protocol Constants (LOCKED)
# ---------------------------------------------------------------------

PROTOCOL_VERSION = 1

MAX_PAYLOAD_KEYS = 128
MAX_MESSAGE_SIZE = 1_000_000  # bytes (1 MB)


# ---------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------

def encode_message(message: Message) -> bytes:
    """
    Encode a Message into bytes for network transmission.

    Format:
    - Canonical JSON
    - UTF-8 encoded
    - Newline-delimited framing
    """

    obj = {
        "v": PROTOCOL_VERSION,
        "type": message.type,
        "payload": _sanitize_payload(message.payload),
    }

    encoded = json.dumps(
        obj,
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    )

    data = (encoded + "\n").encode("utf-8")

    if len(data) > MAX_MESSAGE_SIZE:
        raise ValueError("Encoded message exceeds size limit")

    return data


# ---------------------------------------------------------------------
# Payload Sanitization
# ---------------------------------------------------------------------

def _sanitize_payload(payload: Any) -> Any:
    """
    Ensure payload is JSON-serializable and deterministic.

    Allowed types:
    - None
    - str, int, bool
    - list (recursive)
    - dict[str, allowed]
    """

    if payload is None:
        return None

    if isinstance(payload, (str, int, bool)):
        return payload

    if isinstance(payload, list):
        return [_sanitize_payload(item) for item in payload]

    if isinstance(payload, dict):
        if len(payload) > MAX_PAYLOAD_KEYS:
            raise ValueError("Payload contains too many keys")

        clean: Dict[str, Any] = {}
        for key, value in payload.items():
            clean[str(key)] = _sanitize_payload(value)
        return clean

    raise TypeError(f"Unsupported payload type: {type(payload)}")


# ---------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------

def decode_message(data: Union[bytes, str]) -> Message:
    """
    Decode a Message from raw wire data.

    Raises ValueError on malformed input.
    """

    if isinstance(data, bytes):
        if len(data) > MAX_MESSAGE_SIZE:
            raise ValueError("Incoming message exceeds size limit")
        text = data.decode("utf-8")
    else:
        text = data

    obj = json.loads(text)

    if not isinstance(obj, dict):
        raise ValueError("Invalid message format")

    if obj.get("v") != PROTOCOL_VERSION:
        raise ValueError("Unsupported protocol version")

    if "type" not in obj or "payload" not in obj:
        raise ValueError("Malformed message")

    return Message(
        type=obj["type"],
        payload=obj["payload"],
    )
