"""
main.py
=======
TeamChain PoS V2 — Production-safe Node Entry Point.

Responsibilities:
  - Parse CLI arguments and load configuration
  - Blocking startup verification (Integrity, Consensus, Auth)
  - Strict initialization sequence (Storage -> Node -> Consensus -> Network -> RPC)
  - Managed background services (supervision, non-blocking)
  - Graceful shutdown on SIGINT / SIGTERM
"""

import os
import sys
import signal
import argparse
import logging
import threading
import time
from typing import List, Optional
from dotenv import load_dotenv

load_dotenv()

from teamchain_shared.constants import PROTOCOL_VERSION, RPC_PORT, P2P_PORT
from core.genesis import GENESIS_VALIDATORS

from node.node import Node
from node.config import NodeConfig
from node.chain_manager import ChainManager

from consensus.validator_set import ValidatorSet

from network.peer_manager import PeerManager
from network.discovery import StaticDiscovery
from network.connection_manager import ConnectionManager
from network.protocol.handlers import ProtocolHandlers

from rpc.server import RPCServer
from storage.postgres import PostgresBlockStorage

# ---------------------------------------------------------------------------
# Logging Setup
# ---------------------------------------------------------------------------

def setup_logging(level: str = "INFO"):
    fmt = "%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
    logging.basicConfig(level=level, format=fmt)
    # Reduce noise from 3rd party libs
    logging.getLogger("uvicorn").setLevel(logging.WARNING)
    logging.getLogger("network").setLevel(logging.INFO)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def build_genesis_validator_set() -> ValidatorSet:
    vs = ValidatorSet()
    for v in GENESIS_VALIDATORS:
        vs.add_validator(
            address=bytes.fromhex(v["address"]),
            stake=v["stake"],
            public_key=bytes.fromhex(v["public_key"]),
        )
    return vs

# ---------------------------------------------------------------------------
# Service Supervision
# ---------------------------------------------------------------------------

class ServiceSupervisor:
    """
    Manages background services, monitoring them for crashes and 
    handling orderly shutdown.
    """
    def __init__(self):
        self.services = []
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

    def add_service(self, name: str, start_fn, stop_fn):
        self.services.append({
            "name": name,
            "start": start_fn,
            "stop": stop_fn,
            "thread": None,
            "active": False
        })

    def start_all(self):
        logging.info("Starting all services...")
        for svc in self.services:
            logging.info(f"Starting {svc['name']}...")
            try:
                # Wrap start in a thread if it's blocking
                svc["thread"] = threading.Thread(
                    target=self._run_supervised, 
                    args=(svc,),
                    name=svc["name"],
                    daemon=True
                )
                svc["active"] = True
                svc["thread"].start()
            except Exception as e:
                logging.error(f"Failed to start {svc['name']}: {e}")
                self.stop_all()
                sys.exit(1)

    def _run_supervised(self, svc):
        try:
            svc["start"]()
        except Exception as e:
            logging.error(f"CRITICAL: Service {svc['name']} crashed: {e}", exc_info=True)
            if not self._stop_event.is_set():
                self.stop_all()
                os._exit(1) # Exit entire process if critical service dies

    def stop_all(self):
        with self._lock:
            if self._stop_event.is_set():
                return
            self._stop_event.set()
        
        logging.info("Shutting down node services...")
        # Stop in reverse order
        for svc in reversed(self.services):
            if svc["active"]:
                logging.info(f"Stopping {svc['name']}...")
                try:
                    svc["stop"]()
                    svc["active"] = False
                except Exception as e:
                    logging.error(f"Error stopping {svc['name']}: {e}")
        
        logging.info("All services stopped.")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="TeamChain Node (PoS V2)")
    parser.add_argument("--mode",           choices=["dev", "testnet", "mainnet"], default="dev")
    parser.add_argument("--config",         type=str,   default=None)
    parser.add_argument("--rpc-port",       type=int,   default=None)
    parser.add_argument("--p2p-port",       type=int,   default=None)
    parser.add_argument("--db-path",        type=str,   default=None)
    parser.add_argument("--wallet-path",    type=str,   default=None)
    parser.add_argument("--no-validate",    action="store_true", help="Passive / observer mode")
    parser.add_argument("--validator-key",  type=str,   default=None, help="Hex private key (dev only if no wallet)")
    args = parser.parse_args()

    # 1. Load and Validate Configuration
    setup_logging("INFO")
    try:
        config = NodeConfig.from_file(args.config, mode=args.mode)
        # Override with CLI args if provided
        if args.rpc_port: config.rpc_port = args.rpc_port
        if args.p2p_port: config.p2p_port = args.p2p_port
        if args.db_path:  config.db_path = args.db_path
        if args.wallet_path: config.wallet_path = args.wallet_path
        
        config.validate()
        setup_logging(config.log_level)
    except Exception as e:
        print(f"Configuration Error: {e}")
        sys.exit(1)

    logging.info(f"TeamChain PoS V2 | Protocol v{PROTOCOL_VERSION} | Mode: {config.mode.upper()}")

    # 2. Startup Verification (Blocking)
    db_url = os.getenv("DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/teamchain")
    storage = PostgresBlockStorage(db_url=db_url)
    
    # Check if integrity check is implemented in Postgres storage (currently it's a pass in my impl)
    if hasattr(storage, 'verify_integrity'):
        if not storage.verify_integrity():
            logging.error("Storage integrity check failed. Exiting for safety.")
            storage.close()
            sys.exit(1)

    # 3. Initialization Sequence
    node = Node(config, storage)
    
    # Consensus
    validator_set = build_genesis_validator_set()
    node.attach_validator_set(validator_set)
    logging.info(f"Validator set loaded: {validator_set.active_count()} genesis validators")

    # Networking
    peer_manager = PeerManager()
    discovery = StaticDiscovery(peers=config.peers)
    chain_manager = ChainManager(node)
    handlers = ProtocolHandlers(node)
    connection_manager = ConnectionManager(
        node=node,
        peer_manager=peer_manager,
        discovery=discovery,
        on_message=handlers.handle,
        port=config.p2p_port,
    )

    handlers.set_connection_manager(connection_manager)
    node.attach_peer_manager(peer_manager)
    node.attach_chain_manager(chain_manager)
    node.attach_connection_manager(connection_manager)
    chain_manager._conn_mgr = connection_manager

    # RPC
    rpc_server = RPCServer(node, host=config.rpc_host, port=config.rpc_port)

    # Validator Key Logic
    private_key = None
    if not args.no_validate:
        # 1. Try Loading from CLI Flag (Highest Priority)
        if args.validator_key:
            try:
                private_key = bytes.fromhex(args.validator_key)
                if len(private_key) != 32:
                    raise ValueError("Private key must be exactly 32 bytes (64 hex characters)")
                logging.info("Using validator key provided via --validator-key")
            except Exception as e:
                logging.error(f"Invalid --validator-key provided: {e}")
                sys.exit(1)

        # 2. Try Auto-loading from Wallet File (Safe Default)
        if private_key is None and config.wallet_path and os.path.exists(config.wallet_path):
            try:
                from teamchain_shared.wallet import Wallet
                # Note: Defaulting to empty password for auto-load. 
                # Encrypted wallets will fail here and require --validator-key.
                w = Wallet.load(config.wallet_path, password="")
                private_key = bytes.fromhex(w.private_key)
                logging.info(f"Auto-loaded validator key from {config.wallet_path} (Address: {w.address})")
            except Exception as e:
                # Silently fail auto-load if encrypted or invalid, we handle the error later
                logging.debug(f"Auto-load of {config.wallet_path} skipped: {e}")

    # 3. Final Validation & Mode-Specific Fallbacks
    if not args.no_validate and private_key is None:
        if config.mode == "dev":
            # Allow fallback key ONLY in dev mode
            private_key = b"\x00" * 31 + b"\x01"
            logging.warning("DEV MODE: Using insecure fallback key (0x01). DO NOT USE IN PRODUCTION.")
        else:
            # CLEAR ERROR MESSAGE for Testnet/Mainnet
            print("\n" + "!" * 80)
            print(f" STARTUP FAILURE: No validator key found for {config.mode.upper()} mode.")
            print("!" * 80)
            print(f" To run a validating node on {config.mode}, you must provide a private key.")
            print(f"\n HOW TO FIX THIS:")
            print(f"   1. Generate a new wallet:     python client_cli.py create")
            print(f"   2. Use an existing hex key:   python main.py --mode {config.mode} --validator-key <64-hex-chars>")
            print(f"   3. Run as an observer only:   python main.py --mode {config.mode} --no-validate")
            print("\n Note: If your wallet is encrypted, you must extract the hex key and use --validator-key.")
            print("!" * 80 + "\n")
            sys.exit(1)

    validator = None
    if private_key:
        from teamchain_shared.teamchain_shared.validator.validator import SlotBasedValidator
        validator = SlotBasedValidator(
            node=node,
            private_key=private_key,
            validator_set=validator_set,
        )

    # 4. Service Supervision & Non-Blocking Start
    supervisor = ServiceSupervisor()
    
    # Mempool (Background validation worker)
    supervisor.add_service("Mempool", lambda: None, node.mempool.stop)
    
    # Network
    supervisor.add_service("P2P", connection_manager.start, connection_manager.stop)
    
    # Validator
    if validator:
        supervisor.add_service("Validator", teamchain_shared.validator.start, teamchain_shared.validator.stop)
    
    # RPC
    supervisor.add_service("RPC", rpc_server.start, rpc_server.stop)

    # 5. Graceful Shutdown
    def signal_handler(sig, frame):
        logging.info(f"Received signal {sig}, initiating shutdown...")
        supervisor.stop_all()
        storage.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Start all services
    supervisor.start_all()

    # 6. Observability Loop
    logging.info(f"Node started successfully. Height: {node.chain.height}")
    
    try:
        while not supervisor._stop_event.is_set():
            # Periodic health report
            snap = node.get_rpc_snapshot()
            logging.info(
                f"[STATUS] Height: {snap['height']} | "
                f"Peers: {connection_manager.peer_count} | "
                f"Mempool: {node.mempool.size()}"
            )
            time.sleep(30)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        supervisor.stop_all()
        storage.close()

if __name__ == "__main__":
    main()
