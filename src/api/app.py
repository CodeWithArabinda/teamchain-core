# api/app.py

import sys
import os
from flask import Flask, jsonify
from flask_cors import CORS

# Ensure project root is on path
PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.append(PROJECT_ROOT)

from node.node import Node
from miner.miner import Miner

from api.routes.wallet import wallet_bp
from api.routes.explorer import explorer_bp


def create_app() -> Flask:
    """
    Create and configure the Flask API application.

    This API is:
    - the single authority interface to the Node
    - responsible for wallet, explorer, and mining endpoints
    """

    app = Flask(__name__)
    CORS(app)

    # -------------------------------------------------
    # Core system (single authoritative instance)
    # -------------------------------------------------

    node = Node()
    node.miner = Miner(
        node=node,
        miner_address="MINER",
    )

    # -------------------------------------------------
    # API routes
    # -------------------------------------------------

    app.register_blueprint(wallet_bp(node))
    app.register_blueprint(explorer_bp(node))

    # -------------------------------------------------
    # Mining endpoint (explicit, POST-only)
    # -------------------------------------------------

    @app.post("/mine")
    def mine():
        """
        Produce one block from current mempool.
        """
        mined = node.miner.produce_block()
        return jsonify({"mined": mined})

    # -------------------------------------------------
    # Health / sanity check
    # -------------------------------------------------

    @app.get("/health")
    def health():
        return jsonify({
            "status": "ok",
            "height": node.chain.height,
        })

    return app


# -----------------------------------------------------
# Entrypoint
# -----------------------------------------------------

if __name__ == "__main__":
    app = create_app()
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
    )
