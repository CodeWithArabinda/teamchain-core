#!/usr/bin/env python3
"""
TeamChain CLI — tmc
Interact with the TeamChain PoS network from your terminal.
"""

import os
import sys
import json
import argparse
import requests
from typing import Optional, Dict, Any

# ── Dependency check ──────────────────────────────────────────────────────────

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich.theme import Theme
    from rich.text import Text
    from rich.rule import Rule
    from rich import box
except ImportError:
    print("Error: 'rich' library not found.  Install it with:  pip install rich")
    sys.exit(1)

# ── Local imports ─────────────────────────────────────────────────────────────

try:
    from teamchain_shared.wallet import Wallet
except ImportError:
    print("Error: wallet module not found.  Run from the project root.")
    sys.exit(1)

# ── Configuration ─────────────────────────────────────────────────────────────

DEFAULT_NODE    = "http://localhost:8000"
DEFAULT_AUTH    = "http://localhost:8002"
DEFAULT_WALLET  = "teamchain_shared.wallet.json"
DEFAULT_ALIASES = "aliases.json"
DEFAULT_SESSION = "session.json"
COIN_DECIMALS   = 8
COIN_UNIT       = 10 ** COIN_DECIMALS
DEFAULT_FEE     = 10_000   # grains — matches MIN_FEE in teamchain_shared.constants

# ── Theme ─────────────────────────────────────────────────────────────────────

THEME = Theme({
    "info":     "cyan",
    "warning":  "yellow",
    "error":    "bold red",
    "success":  "bold green",
    "header":   "bold magenta",
    "address":  "bright_blue",
    "hash":     "dim white",
    "team":     "bold gold1",
    "muted":    "dim",
    "label":    "bold white",
    "example":  "italic dim cyan",
})

console = Console(theme=THEME, highlight=False)

# ── Formatting helpers ────────────────────────────────────────────────────────

def fmt_team(grains: int) -> str:
    """Convert grains → human-readable TEAM amount with Rich markup."""
    whole = grains // COIN_UNIT
    frac  = grains %  COIN_UNIT
    return f"[team]{whole}.{frac:08d} TEAM[/team]"

def parse_team(s: str) -> int:
    """
    Parse a TEAM amount string into grains (integer).

    Examples:
        "1"       → 100_000_000
        "1.5"     → 150_000_000
        "0.0001"  → 10_000
    """
    s = s.strip()
    if s.count(".") > 1:
        raise ValueError(f"Invalid amount: '{s}'")
    if "." in s:
        whole_s, frac_s = s.split(".", 1)
        frac_s = frac_s[:COIN_DECIMALS].ljust(COIN_DECIMALS, "0")
        return int(whole_s) * COIN_UNIT + int(frac_s)
    return int(s) * COIN_UNIT

def trunc_addr(addr: str, n: int = 10) -> str:
    """Shorten a hex address for display."""
    if not addr:
        return "—"
    return f"{addr[:n]}…{addr[-4:]}" if len(addr) > n + 4 else addr

def normalize_addr(addr: str) -> str:
    """Strip 0x prefix and lowercase."""
    a = addr.strip().lower()
    return a[2:] if a.startswith("0x") else a

def rule(title: str = "") -> None:
    console.print(Rule(title, style="muted"))

# ── Alias manager ─────────────────────────────────────────────────────────────

class AliasManager:
    """Persistent address book stored as JSON."""

    def __init__(self, path: str = DEFAULT_ALIASES):
        self.path    = path
        self.aliases = self._load()

    def _load(self) -> Dict[str, str]:
        if not os.path.exists(self.path):
            return {}
        try:
            with open(self.path) as f:
                return json.load(f)
        except Exception:
            return {}

    def _save(self) -> None:
        with open(self.path, "w") as f:
            json.dump(self.aliases, f, indent=2)

    def _key(self, name: str) -> str:
        return name.lower().lstrip("@")

    def set(self, name: str, address: str) -> None:
        addr = normalize_addr(address)
        if len(addr) != 40:
            raise ValueError(f"Invalid address length: '{address}'")
        self.aliases[self._key(name)] = addr
        self._save()

    def get(self, name: str) -> Optional[str]:
        return self.aliases.get(self._key(name))

    def remove(self, name: str) -> bool:
        key = self._key(name)
        if key in self.aliases:
            del self.aliases[key]
            self._save()
            return True
        return False

    def resolve(self, value: str) -> str:
        """
        Resolve @name → address, or normalise a raw hex address.
        Exits with an error message if an @alias is not found.
        """
        hit = self.get(value)
        if hit:
            return hit
        if value.startswith("@"):
            console.print(f"[error]✗ Alias '{value}' not found.[/error]  "
                          f"Use [info]tmc alias list[/info] to see saved contacts.")
            sys.exit(1)
        return normalize_addr(value)

# ── RPC helpers ───────────────────────────────────────────────────────────────

def rpc_get(node: str, endpoint: str) -> Optional[Dict[str, Any]]:
    url = f"{node.rstrip('/')}/{endpoint.lstrip('/')}"
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    except requests.ConnectionError:
        console.print(f"[error]✗ Cannot reach node at {node}[/error]  "
                      f"Is the node running?  Check [info]--node[/info] flag.")
        sys.exit(1)
    except Exception as e:
        console.print(f"[error]✗ RPC error (GET {endpoint}):[/error] {e}")
        sys.exit(1)

def rpc_post(node: str, endpoint: str, data: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{node.rstrip('/')}/{endpoint.lstrip('/')}"
    try:
        r = requests.post(url, json=data, timeout=15)
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", r.text)
            except Exception:
                detail = r.text
            console.print(f"[error]✗ Request rejected:[/error] {detail}")
            sys.exit(1)
        return r.json()
    except requests.ConnectionError:
        console.print(f"[error]✗ Cannot reach node at {node}[/error]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[error]✗ RPC error (POST {endpoint}):[/error] {e}")
        sys.exit(1)

# ── Command: create ───────────────────────────────────────────────────────────

def cmd_create(args):
    """
    Generate a new wallet and save it to disk.

    USAGE
        tmc create
        tmc create mywallet
        tmc --wallet custom.json create

    NOTES
        If a name is provided, it will be saved as <name>.json.
        Otherwise, it uses the global --wallet path (default: teamchain_shared.wallet.json).
    """
    wallet_path = args.wallet
    if hasattr(args, "name") and args.name:
        wallet_path = args.name if args.name.endswith(".json") else f"{args.name}.json"

    if os.path.exists(wallet_path):
        console.print(f"[warning]⚠  Wallet '{wallet_path}' already exists.[/warning]")
        if input("   Overwrite? [y/N] ").strip().lower() != "y":
            console.print("   Cancelled.")
            return

    import getpass
    password = getpass.getpass("   Set wallet password: ")
    confirm  = getpass.getpass("   Confirm password: ")
    
    if password != confirm:
        console.print("[error]✗ Passwords do not match.[/error]")
        return

    with Progress(SpinnerColumn(), TextColumn("{task.description}"), transient=True) as p:
        p.add_task("Generating secure keypair …", total=None)
        w = Wallet.create()
        w.save(wallet_path, password=password)

    console.print(Panel(
        f"[success]✔  Wallet created successfully[/success]\n\n"
        f"  [label]Address    [/label] [address]{w.address}[/address]\n"
        f"  [label]Public Key [/label] [muted]{w.public_key_hex}[/muted]\n"
        f"  [label]Saved to   [/label] {wallet_path}\n\n"
        f"[error]  ⚠  Keep your wallet file safe and remember your password.[/error]",
        title="New Wallet",
        border_style="green",
        expand=False,
    ))

# ── Session manager ───────────────────────────────────────────────────────────

class SessionManager:
    """Manages auth cookies for interaction with auth_server."""
    def __init__(self, path: str = DEFAULT_SESSION):
        self.path = path
        self.session = self._load()

    def _load(self) -> Dict[str, Any]:
        if not os.path.exists(self.path):
            return {"cookies": {}, "csrf": None}
        try:
            with open(self.path) as f:
                return json.load(f)
        except Exception:
            return {"cookies": {}, "csrf": None}

    def save(self, cookies: dict, csrf: str):
        self.session["cookies"] = cookies
        self.session["csrf"] = csrf
        with open(self.path, "w") as f:
            json.dump(self.session, f, indent=2)

    def clear(self):
        if os.path.exists(self.path):
            os.remove(self.path)
        self.session = {"cookies": {}, "csrf": None}

    @property
    def cookies(self):
        return self.session.get("cookies", {})

    @property
    def csrf(self):
        return self.session.get("csrf")

# ── Command: login ────────────────────────────────────────────────────────────

def cmd_login(args):
    """
    Login to the TeamChain Auth Server.

    USAGE
        tmc login --email <email>
    """
    import getpass
    email = args.email or input("   Email: ").strip()
    password = getpass.getpass("   Password: ")

    session = SessionManager(args.session)
    
    try:
        r = requests.post(
            f"{args.auth}/auth/login",
            json={"email": email, "password": password},
            timeout=10
        )
        if r.status_code != 200:
            console.print(f"[error]✗ Login failed:[/error] {r.json().get('detail', 'Unknown error')}")
            return

        cookies = r.cookies.get_dict()
        # Find CSRF token in cookies
        csrf = cookies.get("teamchain_csrf")
        session.save(cookies, csrf)
        
        console.print(f"[success]✔  Logged in as {email}[/success]")
    except Exception as e:
        console.print(f"[error]✗ Auth error:[/error] {e}")

# ── Command: sync ─────────────────────────────────────────────────────────────

def cmd_sync(args):
    """
    Sync wallet with the Auth Server (push or pull).

    USAGE
        tmc sync push    # Upload local wallet to cloud
        tmc sync pull    # Download wallet from cloud to local
    """
    import getpass
    session = SessionManager(args.session)
    if not session.cookies:
        console.print("[error]✗ Not logged in.[/error]  Use [info]tmc login[/info] first.")
        return

    if args.op == "push":
        try:
            password = getpass.getpass("   Wallet password: ")
            w = Wallet.load(args.wallet, password=password)
            blob = w.get_encrypted_blob(password)
            
            headers = {"X-CSRF-Token": session.csrf}
            r = requests.post(
                f"{args.auth}/auth/wallet",
                json={
                    "address": w.address,
                    "public_key": w.public_key_hex,
                    "encrypted_private_key": blob
                },
                cookies=session.cookies,
                headers=headers,
                timeout=10
            )
            if r.status_code == 200:
                console.print("[success]✔  Wallet pushed to cloud successfully.[/success]")
            else:
                console.print(f"[error]✗ Push failed:[/error] {r.json().get('detail', r.text)}")
        except Exception as e:
            console.print(f"[error]✗ Sync error:[/error] {e}")

    elif args.op == "pull":
        try:
            r = requests.get(
                f"{args.auth}/auth/wallet",
                cookies=session.cookies,
                timeout=10
            )
            if r.status_code != 200:
                console.print(f"[error]✗ Pull failed:[/error] {r.json().get('detail', r.text)}")
                return
            
            data = r.json()
            password = getpass.getpass("   Wallet password: ")
            w = Wallet.from_encrypted_blob(data["encrypted_private_key"], password=password)
            
            if os.path.exists(args.wallet):
                if input(f"   Overwrite local {args.wallet}? [y/N] ").lower() != 'y':
                    return
            
            w.save(args.wallet, password=password)
            console.print(f"[success]✔  Wallet pulled from cloud and saved to {args.wallet}[/success]")
        except Exception as e:
            console.print(f"[error]✗ Sync error:[/error] {e}")

# ── Command: info ─────────────────────────────────────────────────────────────

def cmd_info(args):
    """
    Show node and network status.

    USAGE
        tmc info
        tmc --node http://192.168.1.10:8000 info

    EXAMPLES
        tmc info
    """
    health = rpc_get(args.node, "/health")
    head   = rpc_get(args.node, "/chain/head")

    if not health or not head:
        console.print("[error]✗ Node did not return a valid response.[/error]")
        return

    t = Table(title="Node Status", show_header=False, box=box.ROUNDED, border_style="cyan")
    t.add_column("Field",  style="label",   no_wrap=True)
    t.add_column("Value",  style="default")

    t.add_row("Status",   f"[success]{health.get('status', '?')}[/success]")
    t.add_row("Network",  health.get("network", health.get("env", "?")))
    t.add_row("Height",   str(head.get("height", "?")))
    t.add_row("Head Hash","[hash]" + str(head.get("hash", "?")) + "[/hash]")
    t.add_row("RPC",      args.node)

    console.print(t)

# ── Command: balance ──────────────────────────────────────────────────────────

def cmd_balance(args):
    """
    Check balance, available balance, stake, and nonce for an address.

    USAGE
        tmc balance                        # your wallet
        tmc balance --address 0xABC…      # any address
        tmc balance --address @alice       # alias from address book

    EXAMPLES
        tmc balance
        tmc balance --address @validator1
        tmc balance --address 3f58f4b0e27b3293da5f11a6e660b667e05e570b
    """
    aliases = AliasManager(args.aliases)

    if args.address:
        target = aliases.resolve(args.address)
        label  = f"{args.address}  ({trunc_addr(target)})" if args.address.startswith("@") else trunc_addr(target)
    else:
        try:
            w      = Wallet.load(args.wallet)
            target = w.address
            label  = f"My Wallet  ({trunc_addr(target)})"
        except Exception as e:
            console.print(f"[error]✗ Cannot load wallet:[/error] {e}")
            return

    data = rpc_get(args.node, f"/account/{target}")
    if not data:
        console.print(f"[warning]⚠  Address not found on-chain (never funded).[/warning]")
        return

    balance   = data.get("balance",   0)
    stake     = data.get("stake",     0)
    available = balance - stake
    nonce     = data.get("nonce",     0)

    t = Table(title=f"Account — {label}", show_header=False, box=box.ROUNDED, border_style="cyan")
    t.add_column("Field", style="label",   no_wrap=True)
    t.add_column("Value", style="default")

    t.add_row("Balance",    fmt_team(balance))
    t.add_row("Staked",     fmt_team(stake))
    t.add_row("Available",  fmt_team(available))
    t.add_row("Nonce",      str(nonce))
    t.add_row("Address",    f"[address]{target}[/address]")

    console.print(t)

# ── Command: send ─────────────────────────────────────────────────────────────

def cmd_send(args):
    """
    Send TEAM tokens to another address.

    USAGE
        tmc send --to <address|@alias> --amount <TEAM>
        tmc send --to <address|@alias> --amount <TEAM> --fee <grains> -y

    NOTES
        Only available balance (balance − stake) can be sent.
        Default fee is 0.0001 TEAM (10 000 grains).
        Use -y / --yes to skip the confirmation prompt.

    EXAMPLES
        tmc send --to @alice --amount 10
        tmc send --to 3f58f4b0e27b3293da5f11a6e660b667e05e570b --amount 0.5
        tmc send --to @bob --amount 100 --fee 20000 -y
    """
    try:
        w = Wallet.load(args.wallet)
    except Exception as e:
        console.print(f"[error]✗ Cannot load wallet:[/error] {e}")
        sys.exit(1)

    aliases = AliasManager(args.aliases)

    try:
        amount_grains = parse_team(args.amount)
    except Exception as e:
        console.print(f"[error]✗ Invalid amount:[/error] {e}")
        sys.exit(1)

    if args.fee < DEFAULT_FEE:
        console.print(f"[error]✗ Fee below minimum ({DEFAULT_FEE} grains).[/error]")
        sys.exit(1)

    to_addr = aliases.resolve(args.to)

    # Validate address length
    if len(to_addr) != 40:
        console.print(f"[error]✗ Invalid recipient address (must be 40 hex chars).[/error]")
        sys.exit(1)

    # Fetch current account state
    data = rpc_get(args.node, f"/account/{w.address}")
    if not data:
        console.print("[error]✗ Your address is not found on-chain.  Has the wallet been funded?[/error]")
        sys.exit(1)

    balance   = data.get("balance", 0)
    stake     = data.get("stake",   0)
    nonce     = data.get("nonce",   0)
    available = balance - stake
    total     = amount_grains + args.fee

    # Enforce Option A: only available balance is spendable
    if available < total:
        console.print(Panel(
            f"[error]Insufficient available balance[/error]\n\n"
            f"  [label]Available [/label] {fmt_team(available)}  "
            f"[muted](balance {fmt_team(balance)} − stake {fmt_team(stake)})[/muted]\n"
            f"  [label]Required  [/label] {fmt_team(total)}  "
            f"[muted](amount {fmt_team(amount_grains)} + fee {args.fee} grains)[/muted]",
            border_style="red", expand=False,
        ))
        sys.exit(1)

    # Preview
    preview = Table.grid(padding=(0, 2))
    preview.add_row("[label]From   [/label]", f"[address]{w.address}[/address]")
    preview.add_row("[label]To     [/label]", f"[address]{to_addr}[/address]")
    preview.add_row("[label]Amount [/label]", fmt_team(amount_grains))
    preview.add_row("[label]Fee    [/label]", f"{args.fee} grains")
    preview.add_row("[label]Total  [/label]", fmt_team(total))
    preview.add_row("[label]Nonce  [/label]", str(nonce))

    console.print(Panel(preview, title="Transaction Preview", border_style="cyan", expand=False))

    if not args.yes:
        if input("\n   Confirm? [y/N] ").strip().lower() != "y":
            console.print("   Cancelled.")
            return

    # Build & sign
    try:
        from teamchain_shared.constants import PROTOCOL_VERSION, CHAIN_ID
        from teamchain_shared.schemas.transaction import Transaction
        from teamchain_shared.schemas.encoding import encode_unsigned_transaction, encode_full_transaction
        from teamchain_shared.crypto.hash import hash_bytes
    except ImportError as e:
        console.print(f"[error]✗ Cannot import core modules:[/error] {e}")
        sys.exit(1)

    tx = Transaction(
        version=PROTOCOL_VERSION,
        chain_id=CHAIN_ID,
        nonce=nonce,
        sender=bytes.fromhex(w.address),
        recipient=bytes.fromhex(to_addr),
        value=amount_grains,
        fee=args.fee,
        payload=b"",
        public_key=bytes.fromhex(w.public_key_hex),
        signature=b"",
    )

    signature = w.sign(encode_unsigned_transaction(tx))

    tx_signed = Transaction(
        version=tx.version, chain_id=tx.chain_id, nonce=tx.nonce,
        sender=tx.sender, recipient=tx.recipient, value=tx.value,
        fee=tx.fee, payload=tx.payload, public_key=tx.public_key,
        signature=signature,
    )

    tx_hash = hash_bytes(encode_full_transaction(tx_signed)).hex()

    payload = {
        "version":    tx.version,
        "chain_id":   tx.chain_id,
        "sender":     w.address,
        "recipient":  to_addr,
        "value":      amount_grains,
        "fee":        args.fee,
        "nonce":      nonce,
        "payload":    "",
        "public_key": w.public_key_hex,
        "signature":  signature.hex(),
    }

    with Progress(SpinnerColumn(), TextColumn("{task.description}"), transient=True) as p:
        p.add_task("Broadcasting …", total=None)
        resp = rpc_post(args.node, "/tx/send", payload)

    if resp.get("status") == "accepted":
        console.print(Panel(
            f"[success]✔  Transaction accepted by mempool[/success]\n\n"
            f"  [label]TxID [/label] [hash]{tx_hash}[/hash]",
            border_style="green", expand=False,
        ))
    else:
        console.print(f"[error]✗ Unexpected node response:[/error] {resp}")

# ── Command: mempool ──────────────────────────────────────────────────────────

def cmd_mempool(args):
    """
    View pending (unconfirmed) transactions.

    USAGE
        tmc mempool

    EXAMPLES
        tmc mempool
    """
    data = rpc_get(args.node, "/mempool")
    if not data:
        console.print("[error]✗ No response from node.[/error]")
        return

    txs = data.get("transactions", [])

    rule(f"Mempool — {len(txs)} pending")

    if not txs:
        console.print("[muted]  No pending transactions.[/muted]")
        return

    t = Table(box=box.SIMPLE_HEAD, header_style="bold magenta", show_edge=False)
    t.add_column("From",    style="address", no_wrap=True)
    t.add_column("To",      style="address", no_wrap=True)
    t.add_column("Amount",  justify="right")
    t.add_column("Fee",     justify="right", style="muted")
    t.add_column("Nonce",   justify="center", style="muted")

    for tx in txs:
        t.add_row(
            trunc_addr(tx.get("sender",    "")),
            trunc_addr(tx.get("recipient", "")),
            fmt_team(tx.get("value", 0)),
            str(tx.get("fee", 0)),
            str(tx.get("nonce", 0)),
        )

    console.print(t)

# ── Command: block ────────────────────────────────────────────────────────────

def cmd_block(args):
    """
    Inspect a block by height.

    USAGE
        tmc block <height>

    EXAMPLES
        tmc block 0
        tmc block 100
    """
    data = rpc_get(args.node, f"/blocks/{args.height}")
    if not data:
        console.print(f"[error]✗ Block {args.height} not found.[/error]")
        return
    console.print(Panel(
        json.dumps(data, indent=2),
        title=f"Block #{args.height}",
        border_style="cyan",
    ))

# ── Command: tx ───────────────────────────────────────────────────────────────

def cmd_tx(args):
    """
    Inspect a transaction by hash.

    USAGE
        tmc tx <hash>

    EXAMPLES
        tmc tx a3f8c1d2e4b57690…
    """
    data = rpc_get(args.node, f"/tx/{args.txhash}")
    if not data:
        console.print(f"[error]✗ Transaction not found.[/error]")
        return
    console.print(Panel(
        json.dumps(data, indent=2),
        title="Transaction",
        border_style="cyan",
    ))

# ── Command: alias ────────────────────────────────────────────────────────────

def cmd_alias_set(args):
    """
    Save a name → address mapping to your address book.

    USAGE
        tmc alias set <name> <address>

    EXAMPLES
        tmc alias set alice 3f58f4b0e27b3293da5f11a6e660b667e05e570b
        tmc alias set validator1 0x0f715baf5d4c2ed329785cef29e562f73488c8a2
    """
    aliases = AliasManager(args.aliases)
    try:
        aliases.set(args.name, args.address)
        console.print(
            f"[success]✔  Saved[/success]  "
            f"[info]@{args.name.lstrip('@')}[/info] → [address]{normalize_addr(args.address)}[/address]"
        )
    except Exception as e:
        console.print(f"[error]✗ Failed:[/error] {e}")

def cmd_alias_list(args):
    """
    List all saved contacts.

    USAGE
        tmc alias list

    EXAMPLES
        tmc alias list
    """
    aliases = AliasManager(args.aliases)
    if not aliases.aliases:
        console.print("[muted]  Address book is empty.  Add one with:[/muted]  tmc alias set <name> <address>")
        return

    t = Table(title="Address Book", box=box.ROUNDED, border_style="cyan", header_style="bold magenta")
    t.add_column("Name",    style="info")
    t.add_column("Address", style="address")

    for name, addr in sorted(aliases.aliases.items()):
        t.add_row(f"@{name}", addr)

    console.print(t)

def cmd_alias_rm(args):
    """
    Remove a contact from your address book.

    USAGE
        tmc alias rm <name>

    EXAMPLES
        tmc alias rm alice
    """
    aliases = AliasManager(args.aliases)
    if aliases.remove(args.name):
        console.print(f"[success]✔  Removed[/success]  [info]@{args.name.lstrip('@')}[/info]")
    else:
        console.print(f"[error]✗ Alias '{args.name}' not found.[/error]")

# ── Help banner ───────────────────────────────────────────────────────────────

USAGE_EXAMPLES = """
[header]QUICK START[/header]

  [label]1. Create a wallet[/label]
     [example]tmc create[/example]

  [label]2. Check your balance[/label]
     [example]tmc balance[/example]

  [label]3. Save a contact[/label]
     [example]tmc alias set alice 3f58f4b0e27b3293da5f11a6e660b667e05e570b[/example]

  [label]4. Send tokens[/label]
     [example]tmc send --to @alice --amount 10[/example]
     [example]tmc send --to @alice --amount 0.5 -y[/example]

  [label]5. Inspect the chain[/label]
     [example]tmc info[/example]
     [example]tmc block 100[/example]
     [example]tmc mempool[/example]

[header]GLOBAL FLAGS[/header]

  [label]--node    [/label] Node RPC URL          [muted](default: http://localhost:8000)[/muted]
  [label]--wallet  [/label] Wallet file path      [muted](default: teamchain_shared.wallet.json)[/muted]
  [label]--aliases [/label] Address book path     [muted](default: aliases.json)[/muted]

[header]COMMANDS[/header]

  [label]create            [/label] Generate a new wallet
  [label]info              [/label] Node and network status
  [label]balance           [/label] Account balance, stake, and available funds
  [label]send              [/label] Transfer TEAM tokens
  [label]mempool           [/label] View unconfirmed transactions
  [label]block <height>    [/label] Inspect a block
  [label]tx <hash>         [/label] Inspect a transaction
  [label]alias set         [/label] Add a contact to address book
  [label]alias list        [/label] List all contacts
  [label]alias rm          [/label] Remove a contact

[header]HELP FOR ANY COMMAND[/header]
  [example]tmc <command> --help[/example]
"""

def print_banner() -> None:
    console.print(Panel(
        USAGE_EXAMPLES,
        title="[bold magenta]TeamChain CLI — tmc[/bold magenta]",
        border_style="magenta",
        expand=False,
    ))

# ── Argument parser ───────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tmc",
        description="TeamChain CLI — interact with the PoS network.",
        add_help=True,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--node",    default=DEFAULT_NODE,    metavar="URL",
                        help=f"Node RPC endpoint  (default: {DEFAULT_NODE})")
    parser.add_argument("--auth",    default=DEFAULT_AUTH,    metavar="URL",
                        help=f"Auth server endpoint (default: {DEFAULT_AUTH})")
    parser.add_argument("--wallet",  default=DEFAULT_WALLET,  metavar="FILE",
                        help=f"Wallet file path   (default: {DEFAULT_WALLET})")
    parser.add_argument("--aliases", default=DEFAULT_ALIASES, metavar="FILE",
                        help=f"Address book path  (default: {DEFAULT_ALIASES})")
    parser.add_argument("--session", default=DEFAULT_SESSION, metavar="FILE",
                        help=f"Session file path  (default: {DEFAULT_SESSION})")

    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # login
    p_login = sub.add_parser(
        "login",
        help="Login to the Auth Server",
        description=cmd_login.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_login.add_argument("--email", help="Account email")

    # sync
    p_sync = sub.add_parser(
        "sync",
        help="Synchronize wallet with cloud",
        description=cmd_sync.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_sync.add_argument("op", choices=["push", "pull"], help="Operation: push (upload) or pull (download)")

    # create
    p_create = sub.add_parser(
        "create",
        help="Generate a new wallet keypair",
        description=cmd_create.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_create.add_argument("name", nargs="?", help="Optional custom name for the wallet file (e.g. 'mywallet')")

    # info
    sub.add_parser(
        "info",
        help="Show node and network status",
        description=cmd_info.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # balance
    p_bal = sub.add_parser(
        "balance",
        help="Check account balance, stake, and available funds",
        description=cmd_balance.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_bal.add_argument("--address", metavar="ADDR|@ALIAS",
                       help="Address or @alias to inspect (default: your wallet)")

    # send
    p_send = sub.add_parser(
        "send",
        help="Send TEAM tokens to another address",
        description=cmd_send.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_send.add_argument("--to",     required=True, metavar="ADDR|@ALIAS",
                        help="Recipient address or @alias")
    p_send.add_argument("--amount", required=True, metavar="TEAM",
                        help="Amount to send in TEAM (e.g. 1.5)")
    p_send.add_argument("--fee",    type=int, default=DEFAULT_FEE, metavar="GRAINS",
                        help=f"Network fee in grains (default: {DEFAULT_FEE})")
    p_send.add_argument("-y", "--yes", action="store_true",
                        help="Skip confirmation prompt")

    # mempool
    sub.add_parser(
        "mempool",
        help="View pending (unconfirmed) transactions",
        description=cmd_mempool.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # block
    p_blk = sub.add_parser(
        "block",
        help="Inspect a block by height",
        description=cmd_block.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_blk.add_argument("height", type=int, metavar="HEIGHT",
                       help="Block height (0 = genesis)")

    # tx
    p_tx = sub.add_parser(
        "tx",
        help="Inspect a transaction by hash",
        description=cmd_tx.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_tx.add_argument("txhash", metavar="HASH",
                      help="Full transaction hash (hex)")

    # alias
    p_alias = sub.add_parser(
        "alias",
        help="Manage your address book (add, list, remove contacts)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    asub = p_alias.add_subparsers(dest="subcommand", metavar="<subcommand>")

    ap_set = asub.add_parser(
        "set",
        help="Save a name → address mapping",
        description=cmd_alias_set.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap_set.add_argument("name",    help="Contact name (e.g. alice)")
    ap_set.add_argument("address", help="40-char hex address (with or without 0x)")

    asub.add_parser(
        "list",
        help="List all saved contacts",
        description=cmd_alias_list.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    ap_rm = asub.add_parser(
        "rm",
        help="Remove a contact by name",
        description=cmd_alias_rm.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap_rm.add_argument("name", help="Contact name to remove")

    return parser

# ── Entry point ───────────────────────────────────────────────────────────────

DISPATCH = {
    "login":   cmd_login,
    "sync":    cmd_sync,
    "create":  cmd_create,
    "info":    cmd_info,
    "balance": cmd_balance,
    "send":    cmd_send,
    "mempool": cmd_mempool,
    "block":   cmd_block,
    "tx":      cmd_tx,
}

ALIAS_DISPATCH = {
    "set":  cmd_alias_set,
    "list": cmd_alias_list,
    "rm":   cmd_alias_rm,
}

def main() -> None:
    parser = build_parser()
    args   = parser.parse_args()

    if not args.command:
        print_banner()
        sys.exit(0)

    try:
        if args.command == "alias":
            if not args.subcommand:
                # Show alias-specific help
                parser.parse_args(["alias", "--help"])
                return
            ALIAS_DISPATCH[args.subcommand](args)
        else:
            DISPATCH[args.command](args)
    except KeyboardInterrupt:
        console.print("\n[warning]⚠  Cancelled.[/warning]")
    except SystemExit:
        raise
    except Exception as e:
        console.print(f"[error]✗ Unexpected error:[/error] {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()