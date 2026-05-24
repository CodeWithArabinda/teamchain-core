"""
Node runtime configuration.

NODE LAYER (NON-AUTHORITATIVE):
- Affects ONLY local node behavior
- Does NOT affect consensus
- Does NOT affect protocol law

Safe to change without forking the network.
"""

import os
import logging
import json
import sys
from dataclasses import dataclass, field
from typing import List, Optional

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

logger = logging.getLogger(__name__)

@dataclass
class NodeConfig:
    """
    Runtime configuration for a node instance.
    """
    # Mode: dev, testnet, mainnet
    mode: str = "dev"

    # Human-readable node identifier
    node_name: str = "teamchain-node"

    # Maximum mempool size
    mempool_max_size: int = 10_000

    # Ports
    rpc_port: int = 8000
    p2p_port: int = 9000
    rpc_host: str = "0.0.0.0"

    # Persistence
    db_path: str = "data/node/chain.db"
    wallet_path: str = "teamchain_shared.wallet.json"

    # Networking
    peers: List[str] = field(default_factory=list)
    max_peers: int = 50
    rate_limit: int = 100  # msgs per second

    # Logging
    log_level: str = "INFO"

    # Features
    enable_rpc: bool = True
    enable_rest: bool = True

    @classmethod
    def from_file(cls, path: Optional[str] = None, mode: str = "dev") -> "NodeConfig":
        """Load config from YAML/JSON file."""
        if not path or not os.path.exists(path):
            logger.warning(f"Config file {path} not found or not provided, using defaults for {mode} mode")
            config = cls(mode=mode)
        else:
            with open(path, "r") as f:
                try:
                    if path.endswith(".json"):
                        data = json.load(f)
                    elif HAS_YAML:
                        data = yaml.safe_load(f)
                    else:
                        logger.error("YAML library not found, cannot parse .yaml file. Use .json instead.")
                        raise ImportError("PyYAML missing")
                    
                    data = data or {}
                    # Apply mode-specific overrides if they exist in the file
                    mode_data = data.get(mode, {})
                    # Merge base data with mode-specific data
                    combined = {**data, **mode_data}
                    # Remove nested mode blocks to prevent dataclass mismatch
                    for m in ["dev", "testnet", "mainnet"]:
                        combined.pop(m, None)
                    
                    config = cls(mode=mode, **combined)
                except Exception as e:
                    logger.error(f"Failed to parse config file: {e}")
                    raise

        # Ensure database directory exists with secure permissions
        db_dir = os.path.dirname(config.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
            if sys.platform != "win32":
                try:
                    os.chmod(db_dir, 0o700)
                except Exception:
                    pass
                    
        return config

    def validate(self):
        """Fail-fast validation of critical parameters."""
        if self.mode not in ["dev", "testnet", "mainnet"]:
            raise ValueError(f"Invalid mode: {self.mode}")
        
        if self.rpc_port <= 0 or self.rpc_port > 65535:
            raise ValueError(f"Invalid RPC port: {self.rpc_port}")
            
        if self.p2p_port <= 0 or self.p2p_port > 65535:
            raise ValueError(f"Invalid P2P port: {self.p2p_port}")

        if not self.db_path:
            raise ValueError("db_path must be specified")
            
        logger.info(f"Config validated for {self.mode} mode.")
