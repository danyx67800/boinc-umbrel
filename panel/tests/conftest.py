from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

PANEL_ROOT = Path(__file__).resolve().parents[1]
if str(PANEL_ROOT) not in sys.path:
    sys.path.insert(0, str(PANEL_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services import PanelService  # noqa: E402
from tests.fake_boinc import (  # noqa: E402
    ASTEROIDS,
    EINSTEIN,
    ROSETTA,
    FakeBoincServer,
    FakeBoincState,
)


def _write_account_files(state: FakeBoincState, boinc_dir: Path) -> None:
    for index, project in enumerate(state.projects):
        slug = (
            project["master_url"]
            .split("://", 1)[1]
            .rstrip("/")
            .replace("/", "_")
            .replace(".", "_")
            .replace("-", "_")
        )
        (boinc_dir / f"account_{slug}.xml").write_text(
            "<account>\n"
            f"    <master_url>{project['master_url']}</master_url>\n"
            f"    <authenticator>{str(index + 1) * 32}</authenticator>\n"
            f"    <project_name>{project['project_name']}</project_name>\n"
            "<project_preferences>\n"
            f"    <resource_share>{project['resource_share']:.0f}</resource_share>\n"
            "</project_preferences>\n"
            "</account>\n",
            encoding="utf-8",
        )


@pytest.fixture
def fake_env(tmp_path: Path):
    boinc_dir = tmp_path / "boinc"
    boinc_dir.mkdir()
    state = FakeBoincState()
    state.account_dir = str(boinc_dir)
    _write_account_files(state, boinc_dir)
    server = FakeBoincServer(state).start()

    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "stat").write_text("cpu  100 0 50 850 0 0 0 0 0 0\n", encoding="utf-8")
    (proc / "meminfo").write_text(
        "MemTotal:       16777216 kB\n"
        "MemFree:         4000000 kB\n"
        "MemAvailable:    8388608 kB\n",
        encoding="utf-8",
    )

    sysroot = tmp_path / "sys"
    zone = sysroot / "class" / "thermal" / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("x86_pkg_temp\n", encoding="utf-8")
    (zone / "temp").write_text("45000\n", encoding="utf-8")

    data_dir = tmp_path / "panel"
    data_dir.mkdir()

    settings = Settings(
        version="0.1.0",
        boinc_host="127.0.0.1",
        boinc_port=server.port,
        rpc_password=state.password,
        data_dir=data_dir,
        boinc_data_dir=boinc_dir,
        fallback_projects=PANEL_ROOT / "data" / "projects_fallback.xml",
        proc_root=proc,
        thermal_root=sysroot,
        background=False,
        sample_interval=10.0,
        poll_interval=0.005,
        attach_timeout=5.0,
        rpc_timeout=2.0,
        github_repo="danyx123/boinc-umbrel",
    )
    env = SimpleNamespace(
        state=state,
        server=server,
        settings=settings,
        tmp_path=tmp_path,
        boinc_dir=boinc_dir,
        proc=proc,
        sysroot=sysroot,
        data_dir=data_dir,
        rosetta=ROSETTA,
        einstein=EINSTEIN,
        asteroids=ASTEROIDS,
    )
    try:
        yield env
    finally:
        server.stop()


@pytest.fixture
def service(fake_env):
    svc = PanelService(fake_env.settings)
    svc.updates.fetcher = lambda url, headers: (404, {})
    return svc


@pytest.fixture
def client(fake_env):
    app = create_app(fake_env.settings)
    app.state.service.updates.fetcher = lambda url, headers: (404, {})
    with TestClient(app) as test_client:
        yield test_client


def compute_payload(**overrides):
    base = {
        "cpu_usage_limit": 80,
        "max_cpu_cores": 2,
        "ram_max_pct": 60,
        "disk_max_used_pct": 85,
        "disk_max_used_gb": 10,
        "disk_min_free_gb": 0.1,
        "compute_mode": "always",
        "schedule_enabled": False,
        "start_hour": 0,
        "end_hour": 0,
        "net_schedule_enabled": False,
        "net_start_hour": 0,
        "net_end_hour": 0,
        "max_upload_kbps": 0,
        "max_download_kbps": 0,
        "daily_xfer_limit_mb": 0,
        "daily_xfer_period_days": 0,
        "gpu_enabled": False,
        "idle_cpu_threshold_pct": 25,
        "idle_wait_seconds": 60,
        "temp_limit_c": 0,
    }
    base.update(overrides)
    return base
