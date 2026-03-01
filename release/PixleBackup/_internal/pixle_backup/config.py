import json
import os
import shutil
from typing import Any, Dict
from pathlib import Path

from .app_paths import config_dir, config_template_dir

# Default config path now uses app_paths to handle frozen/non-frozen
DEFAULT_CONFIG_PATH = str(config_dir() / "pixle.config.json")


def load_config(path: str = None) -> Dict[str, Any]:
    """Load config from path, or use default (app_root/config/pixle.config.json).
    
    If config doesn't exist, returns empty dict (caller should initialize).
    """
    if path is None:
        path = DEFAULT_CONFIG_PATH
    
    if not os.path.exists(path):
        # Try bundled template first (for frozen exe), then local
        template = config_template_dir() / "pixle.config.json.bak"
        if not template.exists():
            template = config_dir() / "pixle.config.json.bak"
        if template.exists():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(template, path)
        else:
            return {}
    
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_config(cfg: Dict[str, Any], path: str = None) -> None:
    """Save config to path, or use default (app_root/config/pixle.config.json)."""
    if path is None:
        path = DEFAULT_CONFIG_PATH
    
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
