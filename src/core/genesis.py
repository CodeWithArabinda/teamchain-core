"""
core/genesis.py
===============
TeamChain PoS — Genesis block and genesis state.

PROTOCOL LAW:
  - Defines the birth of the chain
  - Absolute consensus anchor
  - Fully deterministic
  - Cryptographically frozen mappings

ECONOMIC MODEL:
  - Fixed TOTAL_SUPPLY (imported from teamchain_shared.constants — not redefined here)
  - ~60% of supply locked in treasury at genesis; released via economics.py
  - ~40% circulates at launch (community pool, validators, ecosystem wallets)
  - No mining, no halving, no inflation

⚠️  HARD FORK WARNING
    Changing ANY value in this file constitutes a hard fork.
    This file defines the birth state of money and consensus.
"""

from types import MappingProxyType

from teamchain_shared.constants import (
    GENESIS_TIMESTAMP,
    CHAIN_ID,
    PROTOCOL_VERSION,
    TOTAL_SUPPLY,
    TOTAL_LOCKED,
    CIRCULATING_AT_GENESIS,
    TREASURY_ADDRESS,
    MIN_VALIDATOR_STAKE,
    UNIT,
    TEAM,
)
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.schemas.block import Block, BlockHeader
from core.state.state import State
from core.state.merkle import compute_state_root


# ===========================================================================
# SECTION 1 — GENESIS PARAMETERS (LOCKED)
# ===========================================================================

GENESIS_HEIGHT:            int   = 0
GENESIS_PARENT_HASH:       bytes = b"\x00" * 32
GENESIS_PROPOSER:          bytes = b"\x00" * 20
GENESIS_VALIDATOR_SIGNATURE: bytes = b"\x00" * 64

# ===========================================================================
# SECTION 2 — SUPPLY ACCOUNTING (read-only reference)
# ===========================================================================
#
# At genesis the total supply is partitioned into two buckets:
#
#   TOTAL_LOCKED            ← sits in the treasury; released block-by-block
#   CIRCULATING_AT_GENESIS  ← immediately spendable (community, validators …)
#
# Both values are imported from teamchain_shared.constants.  Do NOT redeclare them here.
#
# The assert at the bottom of this section verifies the partition is exact.

assert TOTAL_LOCKED + CIRCULATING_AT_GENESIS == TOTAL_SUPPLY, (
    "constants.py partition error: TOTAL_LOCKED + CIRCULATING_AT_GENESIS != TOTAL_SUPPLY"
)

# ===========================================================================
# SECTION 3 — GENESIS BALANCES (EXPLICIT & AUDITABLE)
# ===========================================================================
#
# Layout of CIRCULATING_AT_GENESIS (40% of total supply = 400_000_000 TMC):
#
#   treasury_wallet  → TOTAL_LOCKED          (60% — locked, vesting)
#   community_pool   → 30_000_000 TMC        (ecosystem grants & governance)
#   ecosystem_wallet → 20_000_000 TMC        (partnerships & integrations)
#   founder_wallet   → 10_000_000 TMC        (founding team allocation)
#   reserve_wallet   →  7_000_000 TMC        (operational reserve)
#   validator_pool   → remainder of pool     (future validator onboarding; also acts as validator_3)
#   validator_0 / my_wallet          →  1_000 TMC (fully staked)
#   validator_1 / default_validator  →  1_000 TMC (fully staked)
#   validator_2 / test_wallet_1      →  1_000 TMC (fully staked)
#   validator_4 / test_wallet_3      →  1_000 TMC (fully staked)
#
# All amounts are in grains (integer).  TEAM(x) converts whole TMC → grains.
#
# ⚠️  Genesis validators (0–2, 4) have balance == stake (zero liquid surplus).
#     validator_pool / validator_3 holds the residual circulating supply and
#     therefore has a large liquid balance beyond its stake.  This is by design.
#     Replace with a dedicated multisig wallet before mainnet.

# Stake amount used for every genesis validator (must be >= MIN_VALIDATOR_STAKE).
_VALIDATOR_STAKE: int = TEAM(1_000_000)   # 1,000,000 TMC = 100,000,000,000,000 grains

# Number of genesis validators (must match GENESIS_VALIDATORS tuple below).
_N_VALIDATORS: int = 5

# Pool available for non-treasury, non-validator circulating supply.
_VALIDATOR_TOTAL: int   = _VALIDATOR_STAKE * _N_VALIDATORS
_POOL_CIRCULATING: int  = CIRCULATING_AT_GENESIS - _VALIDATOR_TOTAL

# Named allocations (must sum to _POOL_CIRCULATING).
_COMMUNITY_POOL:   int  = TEAM(1_000_000_000_000)
_ECOSYSTEM_WALLET: int  = TEAM(700_000_000_000)
_FOUNDER_WALLET:   int  = TEAM(1_000_000_000_000)
_RESERVE_WALLET:   int  = TEAM(300_000_000_000)
_VALIDATOR_POOL:   int  = _POOL_CIRCULATING - (
    _COMMUNITY_POOL + _ECOSYSTEM_WALLET + _FOUNDER_WALLET + _RESERVE_WALLET
)  # absorbs any arithmetic remainder → keeps the supply assertion exact

assert _VALIDATOR_POOL >= 0, (
    "Pool circulating allocation overflow — reduce named wallet amounts"
)

# ---------------------------------------------------------------------------
# Frozen balance map — treasury holds the majority.
# All keys are raw 20-byte address objects; values are grains (int).
# ---------------------------------------------------------------------------

GENESIS_BALANCES: MappingProxyType = MappingProxyType({
    # ── Treasury (locked supply, released by economics.py) ──────────────────
    bytes.fromhex(TREASURY_ADDRESS[2:]):                   TOTAL_LOCKED,

    # ── Circulating: protocol & ecosystem wallets ────────────────────────────
    # community_pool 
    bytes.fromhex("5f30ba424a092904f9fc8768aa29a6baa3cb2585"): _COMMUNITY_POOL,
    # ecosystem_wallet 
    bytes.fromhex("5058ec9217049bb4a61bb007df794ee77769bcee"): _ECOSYSTEM_WALLET,
    # founder_wallet 
    bytes.fromhex("b76283b164cde811f570d07d2398f14e392f91fe"):  _FOUNDER_WALLET,
    # reserve_wallet 
    bytes.fromhex("0116d39acc7ab3e8cee5083c4a361d535259e6a8"):   _RESERVE_WALLET,
    # validator_pool  (source for future validator onboarding)
    bytes.fromhex("85cf46d8795c910eb8515737fad9c59eca8f91e7"): _VALIDATOR_POOL + _VALIDATOR_STAKE,

    # ── Circulating: genesis validators (balance == stake, no liquid surplus) ─
    # my_wallet / validator_0
    bytes.fromhex("bbb5a022390d781cf5ddc140a2fb7aa2021b8263"): _VALIDATOR_STAKE,
    # default_validator / validator_1
    bytes.fromhex("3a6f199f1bf836fb65d8df910efff85f2963cd0e"): _VALIDATOR_STAKE,
    # test_wallet_1 / validator_2
    bytes.fromhex("7cdeb807b65f5a5e18509e77b7b1a0f2026ec8c4"): _VALIDATOR_STAKE,
    # test_wallet_3 / validator_4
    bytes.fromhex("dbe9f2d204b7fe13542c6eef303f6389f1c59be4"): _VALIDATOR_STAKE,
})

# ===========================================================================
# SECTION 4 — GENESIS STAKES
# ===========================================================================
#
# Only the five genesis validators pre-stake at genesis.
# Each stake entry MUST satisfy:
#   - amount >= MIN_VALIDATOR_STAKE
#   - amount <= GENESIS_BALANCES[address]     (can't stake more than you hold)
#
# Note: validator_3 (d13acc…) doubles as the validator_pool address and holds
# the bulk of the residual circulating supply beyond its staked 1_000 TMC.
# The treasury and all other non-validator wallets hold zero stake at genesis.

GENESIS_STAKES: MappingProxyType = MappingProxyType({
    # validator_0 — my_wallet
    bytes.fromhex("85cf46d8795c910eb8515737fad9c59eca8f91e7"): _VALIDATOR_STAKE,
    # validator_1 — default_validator
    bytes.fromhex("bbb5a022390d781cf5ddc140a2fb7aa2021b8263"): _VALIDATOR_STAKE,
    # validator_2 — test_wallet_1
    bytes.fromhex("3a6f199f1bf836fb65d8df910efff85f2963cd0e"): _VALIDATOR_STAKE,
    # validator_3 — validator_pool (used as validator)
    bytes.fromhex("7cdeb807b65f5a5e18509e77b7b1a0f2026ec8c4"): _VALIDATOR_STAKE,
    # validator_4 — test_wallet_3
    bytes.fromhex("dbe9f2d204b7fe13542c6eef303f6389f1c59be4"): _VALIDATOR_STAKE,
})

# ===========================================================================
# SECTION 5 — NONCES (deterministic, zero-initialised)
# ===========================================================================

# Every address that appears in either map starts with nonce 0.
# Use sorted() to guarantee a deterministic iteration order.
_ALL_ADDRESSES: tuple = tuple(
    sorted(set(GENESIS_BALANCES.keys()) | set(GENESIS_STAKES.keys()))
)

GENESIS_NONCES: MappingProxyType = MappingProxyType({
    addr: 0 for addr in _ALL_ADDRESSES
})

# ===========================================================================
# SECTION 6 — GENESIS VALIDATORS (PoS active set)
# ===========================================================================

GENESIS_VALIDATORS: tuple = (
    {
        "address":    "85cf46d8795c910eb8515737fad9c59eca8f91e7",
        "public_key": "02f9dde0c760ec1ffa4fd544c5c7fca16edd071b71c083f0f3d73d9e7848cd11e3",
        "stake":      _VALIDATOR_STAKE,
    },
    {
        "address":    "bbb5a022390d781cf5ddc140a2fb7aa2021b8263",
        "public_key": "022db426537cb197273f036651f0089bf694fedc62298c5eb72cec3a6eb7d4eb06",
        "stake":      _VALIDATOR_STAKE,
    },
    {
        "address":    "3a6f199f1bf836fb65d8df910efff85f2963cd0e",
        "public_key": "027093e40b9c0f9ed56901348f59a9c25befda15563a7a2abde77d206f514f533a",
        "stake":      _VALIDATOR_STAKE,
    },
    {
        "address":    "7cdeb807b65f5a5e18509e77b7b1a0f2026ec8c4",
        "public_key": "039be7b7fcf653f0866ea8708a0e3c450ef3376e5d9f3b48bf147b4236d21a8e71",
        "stake":      _VALIDATOR_STAKE,
    },
    {
        "address":    "dbe9f2d204b7fe13542c6eef303f6389f1c59be4",
        "public_key": "022cf49f1d93c06ae36a0514bb07fc3d3c4dd1149039218c51a7f99706921be01e",
        "stake":      _VALIDATOR_STAKE,
    },
)

assert len(GENESIS_VALIDATORS) == _N_VALIDATORS, (
    f"_N_VALIDATORS mismatch: expected {_N_VALIDATORS}, "
    f"got {len(GENESIS_VALIDATORS)}"
)

# ===========================================================================
# SECTION 7 — SUPPLY & VALIDATOR VALIDATION (CONSENSUS CRITICAL)
# ===========================================================================

# 1. Hard supply cap.
#    Model: stakes are a SUBSET of balances (Option A).
#    A validator's staked coins are already counted inside GENESIS_BALANCES.
#    GENESIS_STAKES is a view of how much of that balance is locked — not a
#    separate bucket.  Adding both would double-count staked coins.
assert sum(GENESIS_BALANCES.values()) == TOTAL_SUPPLY, (
    f"Genesis supply mismatch: "
    f"balances={sum(GENESIS_BALANCES.values())} "
    f"expected={TOTAL_SUPPLY}"
)

# 2. No negative balances or stakes.
assert all(amt >= 0 for amt in GENESIS_BALANCES.values()), "Negative balance at genesis"
assert all(amt >= 0 for amt in GENESIS_STAKES.values()),   "Negative stake at genesis"

# 3. Stake never exceeds the holder's balance.
#    Under Option A, staked coins live inside the balance bucket.
#    Invariant: stakes[addr] <= balances[addr] at all times.
for _addr, _stake in GENESIS_STAKES.items():
    assert _stake <= GENESIS_BALANCES.get(_addr, 0), (
        f"Stake exceeds balance for {_addr.hex()}"
    )

# 4. Validator set integrity — deterministic sort by address before hashing.
_seen_validators: set  = set()
_validator_bytes: bytes = b""

for _v in sorted(GENESIS_VALIDATORS, key=lambda x: x["address"]):
    _v_addr   = bytes.fromhex(_v["address"])
    _v_pubkey = bytes.fromhex(_v["public_key"])
    _v_stake  = _v["stake"]

    assert _v_stake >= MIN_VALIDATOR_STAKE, (
        f"Validator {_v['address']} below minimum stake"
    )
    assert _v_addr not in _seen_validators, (
        f"Duplicate validator {_v['address']}"
    )
    assert hash_bytes(_v_pubkey)[:20] == _v_addr, (
        f"Validator pubkey→address mismatch for {_v['address']}"
    )
    assert GENESIS_STAKES.get(_v_addr, 0) == _v_stake, (
        f"Validator stake/GENESIS_STAKES mismatch for {_v['address']}"
    )

    _seen_validators.add(_v_addr)
    _validator_bytes += _v_addr + _v_pubkey + _v_stake.to_bytes(8, "big")

# Cryptographic fingerprint of the initial validator set.
GENESIS_VALIDATOR_ROOT: bytes = hash_bytes(_validator_bytes)

# ===========================================================================
# SECTION 8 — GENESIS STATE (CANONICAL)
# ===========================================================================

GENESIS_STATE: State = State(
    balances=dict(GENESIS_BALANCES),
    nonces=dict(GENESIS_NONCES),
    stakes=dict(GENESIS_STAKES),
)

# Deterministically computed — never hardcoded.
COMPUTED_STATE_ROOT: bytes = compute_state_root(GENESIS_STATE, GENESIS_VALIDATOR_ROOT)

# ===========================================================================
# SECTION 9 — GENESIS BLOCK
# ===========================================================================

GENESIS_HEADER: BlockHeader = BlockHeader(
    version=PROTOCOL_VERSION,
    chain_id=CHAIN_ID,
    height=GENESIS_HEIGHT,
    parent_hash=GENESIS_PARENT_HASH,
    timestamp=GENESIS_TIMESTAMP,
    tx_root=b"\x00" * 32,
    state_root=COMPUTED_STATE_ROOT,
    receipts_root=b"\x00" * 32,
    proposer=GENESIS_PROPOSER,
    validator_signature=GENESIS_VALIDATOR_SIGNATURE,
)

GENESIS_BLOCK: Block = Block(
    header=GENESIS_HEADER,
    transactions=[],
)