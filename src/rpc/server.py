# rpc/server.py
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from rpc.routes import router
from teamchain_shared.constants import CHAIN_NAME


def create_app(node):
    app = FastAPI(title="TeamChain Node RPC", version="1.0.0")

    # Determine allowed origins based on network mode
    is_testnet = "Testnet" in CHAIN_NAME

    if is_testnet:
        # Testnet: allow all origins (web wallets, explorers, dev tools)
        allowed_origins = ["*"]
    else:
        # Mainnet: restrict to known wallet dev servers
        allowed_origins = [
            "http://localhost:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5174",
        ]

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=not is_testnet,  # credentials not needed with wildcard
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    # attach node to app state
    app.state.node = node

    # Network info endpoint
    @app.get("/network")
    def network_info():
        snap = node.get_rpc_snapshot()
        return {
            "chain_name": CHAIN_NAME,
            "is_testnet": is_testnet,
            "height": snap["height"],
        }

    # Health check
    @app.get("/health")
    def health():
        snap = node.get_rpc_snapshot()
        return {
            "status": "ok",
            "service": "teamchain-node",
            "network": CHAIN_NAME,
            "height": snap["height"],
        }

    # include router
    app.include_router(router)

    return app


class RPCServer:
    """
    Wrapper for the FastAPI RPC server.
    """
    def __init__(self, node, host="0.0.0.0", port=8000):
        self.app = create_app(node)
        self.host = host
        self.port = port

    def start(self):
        """Start the RPC server."""
        print(f"[RPC] Listening on {self.host}:{self.port}")
        uvicorn.run(self.app, host=self.host, port=self.port, log_level="info")

    def stop(self):
        """Stop the RPC server."""
        # Shutdown is typically handled by the main process signals
        # and uvicorn's own shutdown logic.
        pass
