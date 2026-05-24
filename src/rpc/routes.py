# rpc/routes.py
"""
RPC route handlers.

FIX 5: All read endpoints use node.get_rpc_snapshot() to obtain a
consistent, lock-free view of the chain state.  This eliminates
phantom reads where the caller could see chain height H+1 but
account state from height H.
"""

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import JSONResponse
from rpc.schemas import SendTxRequest
from core.errors.validation import ValidationError
from slowapi import Limiter
from slowapi.util import get_remote_address

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)


# -----------------------------------
# Chain Info
# -----------------------------------

@router.get("/chain/height")
def get_chain_height(request: Request):
    node = request.app.state.node
    snap = node.get_rpc_snapshot()
    return {"height": snap["height"]}


@router.get("/chain/head")
def get_chain_head(request: Request):
    node = request.app.state.node
    snap = node.get_rpc_snapshot()
    return {
        "height": snap["height"],
        "hash": snap["head_hash"].hex(),
    }


# -----------------------------------
# Balance
# -----------------------------------

@router.get("/account/{address}")
def get_balance(address: str, request: Request):
    node = request.app.state.node

    try:
        from rpc.schemas import _parse_address
        addr_bytes = _parse_address(address)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid address")

    # FIX 5: Use snapshot for consistent reads
    snap = node.get_rpc_snapshot()
    state = snap["state"]

    balance = state.get_balance(addr_bytes)
    stake = state.get_stake(addr_bytes)
    available = state.get_available(addr_bytes)
    nonce = state.get_nonce(addr_bytes)

    return {
        "address": address,
        "balance": balance,
        "stake": stake,
        "available": available,
        "nonce": nonce,
        "at_height": snap["height"],
    }


# -----------------------------------
# Send Transaction
# -----------------------------------

@router.post("/tx/send")
@limiter.limit("10/minute")
def send_transaction(payload: SendTxRequest, request: Request):
    node = request.app.state.node

    # Log incoming request
    print(f"\n[RPC] Received /tx/send request: {payload.model_dump()}")

    try:
        tx = payload.to_transaction()
    except Exception as e:
        return JSONResponse(
            status_code=400,
            content={
                "error": "malformed_request",
                "message": f"Invalid transaction payload: {str(e)}"
            }
        )

    try:
        # Node will attempt to add to mempool (raises ValidationError on failure)
        node.submit_transaction(tx)
    except ValidationError as e:
        # Specific protocol or mempool error
        return JSONResponse(
            status_code=400,
            content={
                "error": e.code.lower(),
                "message": e.message
            }
        )
    except Exception as e:
        # Unexpected server error
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_error",
                "message": str(e)
            }
        )

    # Broadcast to network
    node.broadcast_tx(tx)

    return {"status": "accepted"}


@router.get("/mempool")
@limiter.limit("30/minute")
def get_mempool(request: Request):
    node = request.app.state.node

    txs = [
        tx.to_dict()
        for tx in node.mempool.all_transactions()
    ]

    return {
        "size": len(txs),
        "transactions": txs,
    }


@router.get("/blocks/{height}")
@limiter.limit("60/minute")
def get_block(height: int, request: Request):
    from teamchain_shared.crypto.block_hash import block_hash_hex

    node = request.app.state.node

    block = node.chain.get_block_by_height(height)
    if block is None:
        raise HTTPException(status_code=404, detail="Block not found")

    data = block.to_dict()
    data["hash"] = block_hash_hex(block)

    return data


from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.schemas.encoding import encode_unsigned_transaction

@router.get("/tx/{tx_hash}")
@limiter.limit("60/minute")
def get_transaction(tx_hash: str, request: Request):
    node = request.app.state.node

    # Search confirmed blocks (O(1) lookup)
    location = node.chain.get_transaction_location(tx_hash)
    if location:
        height, idx = location
        block = node.chain.get_block_by_height(height)
        if block and idx < len(block.transactions):
            return block.transactions[idx].to_dict()

    # Search mempool
    for tx in node.mempool.all_transactions():
        encoded = encode_unsigned_transaction(tx)
        if hash_bytes(encoded).hex() == tx_hash:
            return {
                "status": "pending",
                "transaction": tx.to_dict(),
            }

    raise HTTPException(status_code=404, detail="Transaction not found")

@router.get("/tx_history/{address}")
@limiter.limit("30/minute")
def get_tx_history(address: str, request: Request, page: int = 1, limit: int = 20):
    """
    Fetch transaction history for a specific address.
    NOTE: This is a naive block scanner for dev purposes.
    Production wallets should query an indexed database.
    """
    node = request.app.state.node

    try:
        from rpc.schemas import _parse_address
        addr_bytes = _parse_address(address)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid address")

    snap = node.get_rpc_snapshot()
    head_height = snap["height"]
    
    txs = []
    
    # 1. Search mempool (pending transactions)
    for tx in node.mempool.all_transactions():
        if tx.sender == addr_bytes or tx.recipient == addr_bytes:
            d = tx.to_dict()
            from teamchain_shared.crypto.hash import hash_bytes
            from teamchain_shared.schemas.encoding import encode_unsigned_transaction
            d["hash"] = hash_bytes(encode_unsigned_transaction(tx)).hex()
            d["status"] = "pending"
            d["height"] = None
            txs.append(d)
            
    # 2. Search confirmed chain backwards
    for h in range(head_height, -1, -1):
        if len(txs) >= limit * page:
            break
            
        block = node.chain.get_block_by_height(h)
        if block is None:
            continue
            
        for tx in block.transactions:
            if tx.sender == addr_bytes or tx.recipient == addr_bytes:
                d = tx.to_dict()
                from teamchain_shared.crypto.hash import hash_bytes
                from teamchain_shared.schemas.encoding import encode_unsigned_transaction
                d["hash"] = hash_bytes(encode_unsigned_transaction(tx)).hex()
                d["status"] = "confirmed"
                d["height"] = h
                txs.append(d)
                
    # Paginate
    start = (page - 1) * limit
    end = start + limit
    paginated_txs = txs[start:end]
    
    return {
        "address": address,
        "page": page,
        "limit": limit,
        "total_found": len(txs), # Note: this is total found up to the limit * page
        "transactions": paginated_txs
    }
