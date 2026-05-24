# api/routes/explorer.py

from flask import Blueprint, jsonify


def explorer_bp(node):
    """
    Read-only blockchain explorer endpoints.
    """

    bp = Blueprint("explorer", __name__)

    # ---------------- Status ----------------

    @bp.get("/status")
    def status():
        return jsonify({
            "height": node.chain.height,
            "latest_block": node.chain.last_block.height,
        })

    @bp.get("/height")
    def height():
        return jsonify({
            "height": node.chain.height
        })

    # ---------------- Blocks ----------------

    @bp.get("/block/<int:height>")
    def block_by_height(height: int):
        """
        Fetch block by height.
        """

        # Chain does not expose direct lookup by height,
        # so we iterate deterministically.
        for block in node.chain.iter_blocks():
            if block.height == height:
                return jsonify(block.to_dict())

        return jsonify({"error": "not found"}), 404

    return bp
