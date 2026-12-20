from __future__ import annotations

import subprocess
from pathlib import Path

from app.notifications import NotificationTracker
from app.state import StateStore
from app.updates import UpdateChecker, is_newer, parse_semver
from tests.fake_boinc import EINSTEIN, ROSETTA


def _snapshot():
    return {
        "projects": [
            {
                "master_url": EINSTEIN,
                "project_name": "Einstein@Home",
                "nrpc_failures": 0,
                "master_fetch_failures": 0,
                "flags": {},
            },
            {
                "master_url": ROSETTA,
                "project_name": "Rosetta@home",
                "nrpc_failures": 0,
                "master_fetch_failures": 0,
                "flags": {},
            },
        ],
        "tasks": [],
        "old_results": [
            {
                "project_url": EINSTEIN,
                "result_name": "old_1",
                "app_name": "app",
                "exit_status": 0,
                "completed_time": 1000,
            }
        ],
    }


def test_notifications_baseline_then_new_events(tmp_path):
    store = StateStore(tmp_path / "state.json")
    tracker = NotificationTracker(store)
    assert tracker.process(_snapshot()) == []  # baseline: no flooding
    assert store.snapshot()["tracker_initialized"] is True
    assert tracker.recent() == []

    snap = _snapshot()
    snap["old_results"].append(
        {"project_url": ROSETTA, "result_name": "new_2", "app_name": "rosetta", "exit_status": 0, "completed_time": 2000}
    )
    events = tracker.process(snap)
    assert [e["type"] for e in events] == ["task_completed"]
    assert events[0]["project_name"] == "Rosetta@home"
    assert events[0]["task_name"] == "new_2"
    # Same snapshot again must not duplicate the event.
    assert tracker.process(snap) == []

    snap2 = _snapshot()
    snap2["old_results"] = list(snap["old_results"])
    snap2["tasks"] = [
        {
            "project_url": ROSETTA,
            "name": "bad_3",
            "state": 3,
            "exit_status": 1,
            "active_task": None,
        }
    ]
    events = tracker.process(snap2)
    assert [e["type"] for e in events] == ["task_error"]
    assert set(events[0]) >= {"id", "ts", "type", "severity", "project_url", "task_name"}

    snap3 = _snapshot()
    snap3["projects"][0]["nrpc_failures"] = 3
    events = tracker.process(snap3)
    assert [e["type"] for e in events] == ["project_stuck"]
    assert events[0]["failures"] == 3
    # Within cooldown no repeated alert.
    snap3["projects"][0]["nrpc_failures"] = 4
    assert tracker.process(snap3) == []
    recent = tracker.recent()
    assert len(recent) == 3
    assert recent[0]["ts"] >= recent[-1]["ts"]


def test_semver_and_updates():
    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert parse_semver("garbage") is None
    assert is_newer("v0.2.0", "0.1.0") is True
    assert is_newer("v0.1.0", "0.1.0") is False
    assert is_newer("v0.0.9", "0.1.0") is False

    calls = []

    def fetcher(url, headers):
        calls.append((url, headers))
        return 200, {
            "tag_name": "v0.2.0",
            "name": "BOINC Umbrel 0.2.0",
            "body": "## Novità\n- Miglioramenti",
            "html_url": "https://github.com/danyx123/boinc-umbrel/releases/tag/v0.2.0",
            "published_at": "2026-12-20T10:00:00Z",
            "prerelease": False,
        }

    checker = UpdateChecker(
        "danyx123/boinc-umbrel",
        "0.1.0",
        fetcher=fetcher,
        api_base="https://api.github.com",
        cache_ttl=3600,
    )
    result = checker.check()
    assert result["update_available"] is True
    assert result["latest_version"] == "0.2.0"
    assert "Miglioramenti" in result["changelog"]
    assert calls[0][0] == "https://api.github.com/repos/danyx123/boinc-umbrel/releases/latest"
    assert "User-Agent" in calls[0][1]
    # Cached second call does not hit the network.
    assert checker.check()["update_available"] is True
    assert len(calls) == 1
    assert checker.check(force=True)["update_available"] is True
    assert len(calls) == 2


def test_updates_no_releases_and_errors():
    checker = UpdateChecker("o/r", "0.1.0", fetcher=lambda url, headers: (404, {}))
    result = checker.check()
    assert result["no_releases"] is True
    assert result["update_available"] is False
    assert result["error"] is None

    checker2 = UpdateChecker("o/r", "0.1.0", fetcher=lambda url, headers: (500, {}))
    result2 = checker2.check()
    assert result2["error"] == "update_check_failed"
    assert result2["update_available"] is False

    def boom(url, headers):
        raise RuntimeError("network down")

    checker3 = UpdateChecker("o/r", "0.1.0", fetcher=boom)
    assert checker3.check()["error"] == "update_check_failed"


def test_exports_sh_generates_persistent_secret(tmp_path):
    script = Path(__file__).resolve().parents[2] / "boinc-umbrel" / "exports.sh"
    assert script.is_file()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env = {
        "PATH": "/usr/bin:/bin",
        "EXPORTS_APP_DATA_DIR": str(data_dir),
        "EXPORTS_APP_ID": "boinc-umbrel",
    }
    cmd = [
        "bash",
        "-c",
        f'set -euo pipefail; source "{script}"; printf "%s" "$APP_BOINC_UMBREL_RPC_PASSWORD"',
    ]
    first = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    secret_file = data_dir / "secrets" / "gui_rpc_password"
    assert secret_file.is_file()
    secret1 = first.stdout
    assert len(secret1) == 64
    assert all(ch in "0123456789abcdef" for ch in secret1)
    assert secret_file.read_text().strip() == secret1
    assert (secret_file.stat().st_mode & 0o777) == 0o600
    assert first.stderr == ""
    # Sourcing again is idempotent and does not print the secret by itself.
    second = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    assert second.stdout == secret1
    assert second.stderr == ""
