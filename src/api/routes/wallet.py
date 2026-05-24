
# api/routes/teamchain_shared.wallet.py

from flask import Blueprint, request, jsonify
from teamchain_shared.schemas.transaction import Transaction


def wallet_bp(node):
    bp = Blueprint("wallet", __name__)

    # ---------------- Balance ----------------

    @bp.get("/balance/<address>")
    def balance(address):
        return jsonify({
            "address": address,
            "balance": node.state.balances.get(address, 0),
        })

    # ---------------- Transaction ----------------

    @bp.post("/tx")
    def send_tx():
        try:
            tx_dict = request.get_json()
            print("TX RECEIVED:", tx_dict)

            tx = Transaction.from_dict(tx_dict)
            print("TX PARSED:", tx)

            accepted = node.mempool.add_transaction(tx, node.state)
            print("TX ACCEPTED:", accepted)

            return jsonify({"accepted": accepted})

        except Exception as e:
            print("TX ERROR:", repr(e))
            return jsonify({"accepted": False})

    # ---------------- Faucet (DEV ONLY) ----------------

    @bp.post("/faucet")
    def faucet():
        data = request.get_json()
        address = data.get("address")
        amount = int(data.get("amount", 0))

        if not address or amount <= 0:
            return jsonify({"ok": False}), 400

        # DEV ONLY: directly credit state
        node.state.balances[address] = (
            node.state.balances.get(address, 0) + amount
        )

        return jsonify({
            "ok": True,
            "address": address,
            "balance": node.state.balances[address],
        })

    return bp
