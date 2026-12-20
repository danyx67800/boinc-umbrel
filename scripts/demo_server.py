#!/usr/bin/env python3
"""Run the BOINC Umbrel panel against an in-process fake BOINC client.

Used only for local UI development and screenshots; it never touches a real
BOINC installation. Data lives in a temporary directory.
"""

from __future__ import annotations

import argparse
import math
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "panel"))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services import PanelService  # noqa: E402
from tests.fake_boinc import EINSTEIN, ROSETTA, FakeBoincServer, demo_state  # noqa: E402

WCG = "https://www.worldcommunitygrid.org/"


def write_accounts(state, boinc_dir: Path) -> None:
    for index, project in enumerate(state.projects):
        slug = (
            project["master_url"].split("://", 1)[1].rstrip("/").replace("/", "_").replace(".", "_").replace("-", "_")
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


def seed_history(svc: PanelService) -> None:
    now = int(time.time())
    history = []
    for i in range(61):
        t = now - 600 + i * 10
        phase = i / 6.0
        cpu = max(3.0, min(96.0, 46.0 + 22.0 * math.sin(phase) + 8.0 * math.sin(phase * 2.7) + (i % 5) * 1.2))
        ram = 45.0 + 2.2 * math.sin(phase * 0.8) + (i % 7) * 0.15
        temp = 49.0 + 4.0 * math.sin(phase * 0.7) + 0.8 * math.cos(phase * 2.0)
        history.append({
            "t": t, "cpu_pct": round(cpu, 1), "ram_pct": round(ram, 1),
            "ram_used_bytes": int(ram / 100 * 16 * 1024**3), "ram_total_bytes": 16 * 1024**3,
            "temp_c": round(temp, 1),
        })
    history[-1] = {**history[-1], "t": now}

    def apply(data):
        data["history"] = history
        data["automation"].update({"idle_only": False, "temp_limit_c": 75.0, "idle_cpu_threshold_pct": 25, "idle_wait_seconds": 60})

    svc.store.mutate(apply)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--workdir", default="/tmp/boinc-umbrel-demo")
    parser.add_argument("--keep", action="store_true", help="reuse existing workdir instead of resetting demo state")
    args = parser.parse_args()

    workdir = Path(args.workdir)
    if not args.keep and workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    boinc_dir = workdir / "boinc"
    panel_dir = workdir / "panel"
    proc_dir = workdir / "proc"
    sys_dir = workdir / "sys"
    for folder in (boinc_dir, panel_dir, proc_dir, sys_dir / "class" / "thermal" / "thermal_zone0"):
        folder.mkdir(parents=True, exist_ok=True)

    state = demo_state()
    if not any(p["master_url"] == WCG for p in state.projects):
        state.projects.append({
            "master_url": WCG, "project_name": "World Community Grid", "user_name": "Ada Lovelace",
            "team_name": "Umbrel Volunteers", "resource_share": 25.0, "user_total_credit": 456_789.12,
            "host_total_credit": 321_456.78, "user_expavg_credit": 2_345.67, "host_expavg_credit": 1_876.54,
            "nrpc_failures": 0, "master_fetch_failures": 0, "flags": {},
        })
        state.results.append({
            "name": "MCM1_0200_xyz_0", "wu_name": "MCM1_0200_xyz", "project_url": WCG, "state": 2,
            "exit_status": 0, "estimated_cpu_time_remaining": 5200.0, "resources": "CPU", "active_task": None,
        })
    state.account_dir = str(boinc_dir)
    write_accounts(state, boinc_dir)

    now = int(time.time())
    if not any(row["result_name"] == "rosetta_fresh_done" for row in state.old_results):
        state.old_results.append({"project_url": ROSETTA, "result_name": "rosetta_fresh_done", "app_name": "rosetta_ab", "exit_status": 0, "completed_time": now - 180, "cpu_time": 4210.0, "elapsed_time": 4320.0})
        state.old_results.append({"project_url": EINSTEIN, "result_name": "einstein_O3AS_failed", "app_name": "einstein_O3AS", "exit_status": 1, "completed_time": now - 540, "cpu_time": 300.0, "elapsed_time": 320.0})
    state.add_message("Finished task rosetta_fresh_done (exit status 0)", project=ROSETTA, pri=1)
    state.add_message("Task einstein_O3AS_failed exited with status 1", project=EINSTEIN, pri=3)

    (proc_dir / "stat").write_text("cpu  120000 0 30000 900000 0 0 0 0 0 0\n", encoding="utf-8")
    (proc_dir / "meminfo").write_text("MemTotal:       16777216 kB\nMemFree:         4000000 kB\nMemAvailable:    8388608 kB\n", encoding="utf-8")
    (sys_dir / "class" / "thermal" / "thermal_zone0" / "type").write_text("cpu-thermal\n", encoding="utf-8")
    (sys_dir / "class" / "thermal" / "thermal_zone0" / "temp").write_text("52000\n", encoding="utf-8")

    server = FakeBoincServer(state).start()
    settings = Settings(
        version="0.1.0",
        boinc_host="127.0.0.1",
        boinc_port=server.port,
        rpc_password=state.password,
        data_dir=panel_dir,
        boinc_data_dir=boinc_dir,
        fallback_projects=ROOT / "panel" / "data" / "projects_fallback.xml",
        proc_root=proc_dir,
        thermal_root=sys_dir,
        background=True,
        sample_interval=10.0,
        github_repo="danyx67800/boinc-umbrel",
    )
    app = create_app(settings)
    svc: PanelService = app.state.service
    svc.updates.fetcher = lambda url, headers: (
        200,
        {
            "tag_name": "v0.2.0",
            "name": "BOINC Umbrel 0.2.0",
            "body": "## Novità\n- Grafici di utilizzo più fluidi e leggibili\n- Nuovo wizard di configurazione passo passo\n- Notifiche browser per task completati ed errori\n- Correzioni alla gestione delle priorità dei progetti",
            "html_url": "https://github.com/danyx67800/boinc-umbrel/releases/tag/v0.2.0",
            "published_at": "2026-12-18T10:00:00Z",
            "prerelease": False,
        },
    )
    seed_history(svc)
    try:
        svc.notifications.process(svc._snapshot())  # baseline: existing results do not alert
        # Simulate fresh events for the notifications panel.
        state.projects[0]["nrpc_failures"] = 3
        svc.dashboard()
    except Exception as exc:  # pragma: no cover - demo helper
        print("demo seed warning:", exc)

    import uvicorn

    print(f"Demo panel: http://127.0.0.1:{args.port}  (fake BOINC RPC on 127.0.0.1:{server.port})", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
