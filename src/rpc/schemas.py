# rpc/schemas.py

from pydantic import BaseModel
from teamchain_shared.schemas.transaction import Transaction
from teamchain_shared.constants import PROTOCOL_VERSION


def _parse_address(addr: str) -> bytes:
    """Parse address from hex string, handling optional TC/0x prefix."""
    if addr.startswith("0x") or addr.startswith("TC"):
        return bytes.fromhex(addr[2:])
    return bytes.fromhex(addr)


class SendTxRequest(BaseModel):
    version: int = PROTOCOL_VERSION
    chain_id: int
    sender: str
    recipient: str
    value: int
    fee: int
    nonce: int
    payload: str = ""      # hex-encoded, default empty
    public_key: str
    signature: str

    def to_transaction(self):
        return Transaction(
            version=self.version,
            chain_id=self.chain_id,
            sender=_parse_address(self.sender),
            recipient=_parse_address(self.recipient),
            value=self.value,
            fee=self.fee,
            nonce=self.nonce,
            payload=bytes.fromhex(self.payload) if self.payload else b"",
            public_key=bytes.fromhex(self.public_key),
            signature=bytes.fromhex(self.signature),
        )

