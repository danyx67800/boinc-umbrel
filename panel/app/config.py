"""Runtime configuration for the BOINC Umbrel panel."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

PANEL_ROOT = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    version: str = "0.1.0"
    app_id: str = "boinc-umbrel"
    boinc_host: str = "boinc"
    boinc_port: int = 31416
    rpc_password: str = ""
    data_dir: Path = Path("/data")
    boinc_data_dir: Path = Path("/boinc-data")
    static_dir: Path = field(default_factory=lambda: PANEL_ROOT / "static")
    fallback_projects: Path = field(
        default_factory=lambda: PANEL_ROOT / "data" / "projects_fallback.xml"
    )
    github_repo: str = "danyx67800/boinc-umbrel"
    github_token: Optional[str] = None
    github_api_base: str = "https://api.github.com"
    update_cache_ttl: int = 6 * 3600
    sample_interval: float = 10.0
    history_limit: int = 720
    rpc_timeout: float = 8.0
    attach_timeout: float = 75.0
    poll_interval: float = 0.6
    proc_root: Path = Path("/proc")
    thermal_root: Path = Path("/sys")
    background: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("GITHUB_TOKEN") or None
        return cls(
            version=os.environ.get("APP_VERSION", "0.1.0").strip().lstrip("v") or "0.1.0",
            app_id=os.environ.get("APP_ID", "boinc-umbrel"),
            boinc_host=os.environ.get("BOINC_RPC_HOST", "boinc"),
            boinc_port=_env_int("BOINC_RPC_PORT", 31416),
            rpc_password=os.environ.get("BOINC_RPC_PASSWORD", ""),
            data_dir=Path(os.environ.get("PANEL_DATA_DIR", "/data")),
            boinc_data_dir=Path(os.environ.get("BOINC_DATA_DIR", "/boinc-data")),
            github_repo=os.environ.get("GITHUB_REPO", "danyx67800/boinc-umbrel"),
            github_token=token,
            github_api_base=os.environ.get("GITHUB_API_BASE", "https://api.github.com"),
            update_cache_ttl=_env_int("UPDATE_CACHE_TTL", 6 * 3600),
            sample_interval=_env_float("BOINC_UMBREL_SAMPLE_INTERVAL", 10.0),
            rpc_timeout=_env_float("BOINC_RPC_TIMEOUT", 8.0),
            attach_timeout=_env_float("BOINC_ATTACH_TIMEOUT", 75.0),
            poll_interval=_env_float("BOINC_POLL_INTERVAL", 0.6),
            proc_root=Path(os.environ.get("BOINC_UMBREL_PROC_ROOT", "/proc")),
            thermal_root=Path(os.environ.get("BOINC_UMBREL_THERMAL_ROOT", "/sys")),
            background=os.environ.get("BOINC_UMBREL_BACKGROUND", "1") != "0",
        )

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"
