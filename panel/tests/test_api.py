from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import compute_payload
from tests.fake_boinc import ASTEROIDS, EINSTEIN, ROSETTA


def _error(response):
    body = response.json()
    assert "error" in body, body
    return body["error"]


def test_health_and_security_headers(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["version"] == "0.1.0"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_dashboard_parses_fake_boinc(client):
    response = client.get("/api/dashboard")
    assert response.status_code == 200
    data = response.json()
    assert data["connected"] is True
    assert data["error"] is None
    assert data["client"]["version"] == "8.0.4"
    assert data["host"]["ncpus"] == 4
    assert data["host"]["gpu_available"] is False
    assert data["cc_status"]["task_mode"] == 2
    names = [p["project_name"] for p in data["projects"]]
    assert names == ["Einstein@Home", "Rosetta@home"]
    assert data["totals"]["user_total_credit"] > 1_400_000
    assert data["totals"]["resource_share_total"] == 150.0
    categories = {t["name"]: t["category"] for t in data["tasks"]}
    assert categories["einstein_O3AS_20261220_0001"] == "running"
    assert categories["rosetta_ab_0002"] == "suspended"
    assert categories["rosetta_cd_0003"] == "queued"
    running = next(t for t in data["tasks"] if t["name"] == "einstein_O3AS_20261220_0001")
    assert running["project_name"] == "Einstein@Home"
    assert 0.4 < running["active_task"]["fraction_done"] < 0.45
    assert running["estimated_cpu_time_remaining"] == 2400.0
    assert len(data["old_results"]) == 3
    assert [r["category"] for r in data["old_results"]] == ["completed", "completed", "error"]
    assert data["disk_usage"]["total_bytes"] > 0
    assert "metrics" in data and "history" in data["metrics"]
    assert data["automation"]["temperature"]["max_c"] == 45.0
    assert data["metrics"]["current"]["cpu_pct"] is None  # filled by the background sampler


def test_logs_filters_and_validation(client):
    all_logs = client.get("/api/logs").json()
    assert all_logs["total"] >= 5
    assert all_logs["max_seqno"] == 5
    errors = client.get("/api/logs?level=error").json()
    assert errors["total"] == 1
    assert "HTTP error 500" in errors["messages"][0]["body"]
    rosetta = client.get("/api/logs", params={"project": ROSETTA}).json()
    assert rosetta["total"] == 2
    assert all(m["project"] == ROSETTA for m in rosetta["messages"])
    query = client.get("/api/logs", params={"q": "scheduler"}).json()
    assert query["total"] >= 2
    limited = client.get("/api/logs", params={"limit": 1}).json()
    assert limited["total"] == 5 and len(limited["messages"]) == 1
    after = client.get("/api/logs", params={"after_seqno": 3}).json()
    assert [m["seqno"] for m in after["messages"]] == [4, 5]
    assert client.get("/api/logs?level=bogus").status_code == 422
    assert client.get("/api/logs?limit=0").status_code == 422


def test_project_catalog_from_client(client):
    response = client.get("/api/projects/catalog")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "boinc-client"
    assert data["host_arch"] in ("arm64", "x64", "other")
    by_name = {p["name"]: p for p in data["projects"]}
    assert set(by_name) == {"Einstein@Home", "Rosetta@home", "Asteroids@home"}
    assert by_name["Rosetta@home"]["category"] == "biology"
    assert by_name["Einstein@Home"]["category"] == "physics"
    # Asteroids@home has no ARM64 build in the fixture: compatibility depends on host arch.
    assert by_name["Asteroids@home"]["host_compatible"] is (data["host_arch"] == "x64")
    assert "Linux ARM64" in by_name["Rosetta@home"]["platform_labels"]
    assert "GPU" in by_name["Einstein@Home"]["platform_labels"]
    assert by_name["Asteroids@home"]["description"]


def test_project_config(client):
    ok = client.post("/api/projects/config", json={"project_url": ROSETTA})
    assert ok.status_code == 200
    data = ok.json()
    assert data["name"] == "Rosetta@home"
    assert data["min_passwd_length"] == 6
    assert data["client_account_creation_disabled"] is False
    assert data["terms_of_use"]
    assert len(data["platforms"]) == 2
    disabled = client.post("/api/projects/config", json={"project_url": ASTEROIDS})
    assert disabled.status_code == 200
    assert disabled.json()["account_creation_disabled"] is True
    bad = client.post("/api/projects/config", json={"project_url": "http://insecure.example/"})
    assert bad.status_code == 422
    assert _error(bad)["code"] == "validation_error"


def test_attach_login_register_and_weak_key(client):
    # Detach Rosetta so the login flow can re-attach it.
    assert client.post("/api/projects/action", json={"project_url": ROSETTA, "action": "detach"}).status_code == 200
    projects = client.get("/api/dashboard").json()["projects"]
    assert [p["project_name"] for p in projects] == ["Einstein@Home"]

    wrong = client.post(
        "/api/projects/attach",
        json={"mode": "login", "project_url": ROSETTA, "email": "ada@example.com", "password": "wrong-password"},
    )
    assert wrong.status_code == 400
    assert _error(wrong)["code"] == "invalid_credentials"

    unknown = client.post(
        "/api/projects/attach",
        json={"mode": "login", "project_url": ROSETTA, "email": "nobody@example.com", "password": "secret123"},
    )
    assert unknown.status_code == 400
    assert _error(unknown)["code"] == "account_not_found"

    ok = client.post(
        "/api/projects/attach",
        json={"mode": "login", "project_url": ROSETTA, "email": "ADA@example.com", "password": "secret123"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["verified"] is True
    assert ok.json()["project_name"] == "Rosetta@home"

    duplicate = client.post(
        "/api/projects/attach",
        json={"mode": "login", "project_url": ROSETTA, "email": "ada@example.com", "password": "secret123"},
    )
    assert duplicate.status_code == 409
    assert _error(duplicate)["code"] == "already_attached"

    # Detach again for registration tests.
    assert client.post("/api/projects/action", json={"project_url": ROSETTA, "action": "detach"}).status_code == 200

    disabled = client.post(
        "/api/projects/attach",
        json={
            "mode": "register",
            "project_url": ASTEROIDS,
            "email": "new@example.com",
            "password": "longenough",
            "user_name": "New User",
            "consented_to_terms": True,
        },
    )
    assert disabled.status_code == 409
    assert _error(disabled)["code"] == "registration_disabled"

    short = client.post(
        "/api/projects/attach",
        json={
            "mode": "register",
            "project_url": ROSETTA,
            "email": "new@example.com",
            "password": "123",
            "user_name": "New User",
            "consented_to_terms": True,
        },
    )
    assert short.status_code == 422
    assert _error(short)["code"] == "password_too_short"
    assert _error(short)["fields"]["password"] == "6"

    in_use = client.post(
        "/api/projects/attach",
        json={
            "mode": "register",
            "project_url": ROSETTA,
            "email": "ada@example.com",
            "password": "newpass123",
            "user_name": "Ada",
            "consented_to_terms": True,
        },
    )
    assert in_use.status_code == 400, in_use.text
    assert _error(in_use)["code"] == "email_in_use"

    registered = client.post(
        "/api/projects/attach",
        json={
            "mode": "register",
            "project_url": ROSETTA,
            "email": "grace@example.com",
            "password": "newpass123",
            "user_name": "Grace Hopper",
            "consented_to_terms": True,
        },
    )
    assert registered.status_code == 200, registered.text
    assert registered.json()["verified"] is True

    weak = client.post(
        "/api/projects/attach",
        json={"mode": "weak_key", "project_url": ASTEROIDS, "weak_key": "c" * 32},
    )
    assert weak.status_code == 200, weak.text
    assert weak.json()["verified"] is False
    assert weak.json()["authenticator_received"] is False

    bad_key = client.post(
        "/api/projects/attach",
        json={"mode": "weak_key", "project_url": EINSTEIN, "weak_key": "short"},
    )
    assert bad_key.status_code == 422

    bad_mode = client.post("/api/projects/attach", json={"mode": "magic", "project_url": ROSETTA})
    assert bad_mode.status_code == 422

    names = {p["project_name"] for p in client.get("/api/dashboard").json()["projects"]}
    assert {"Einstein@Home", "Rosetta@home", "Asteroids@home"} <= names


def test_project_actions_and_resource_share(client, fake_env):
    suspended = client.post("/api/projects/action", json={"project_url": ROSETTA, "action": "suspend"})
    assert suspended.status_code == 200
    projects = {p["master_url"]: p for p in client.get("/api/dashboard").json()["projects"]}
    assert projects[ROSETTA]["flags"]["suspended_via_gui"] is True

    assert client.post("/api/projects/action", json={"project_url": ROSETTA, "action": "resume"}).status_code == 200
    projects = {p["master_url"]: p for p in client.get("/api/dashboard").json()["projects"]}
    assert projects[ROSETTA]["flags"]["suspended_via_gui"] is False

    assert client.post("/api/projects/action", json={"project_url": EINSTEIN, "action": "update"}).status_code == 200
    assert client.post("/api/projects/action", json={"project_url": EINSTEIN, "action": "nomorework"}).status_code == 200
    projects = {p["master_url"]: p for p in client.get("/api/dashboard").json()["projects"]}
    assert projects[EINSTEIN]["flags"]["dont_request_more_work"] is True

    missing = client.post("/api/projects/action", json={"project_url": ASTEROIDS, "action": "suspend"})
    assert missing.status_code == 404
    assert _error(missing)["code"] == "project_not_found"
    bad = client.post("/api/projects/action", json={"project_url": EINSTEIN, "action": "destroy"})
    assert bad.status_code == 422

    # Resource share: writes account_*.xml, quits BOINC, waits for it to come back.
    response = client.put("/api/projects/share", json={"project_url": EINSTEIN, "resource_share": 250})
    assert response.status_code == 200, response.text
    assert response.json()["project"]["resource_share"] == 250.0
    assert fake_env.state.quit_count == 1
    assert fake_env.state.find_project(EINSTEIN)["resource_share"] == 250.0
    account_file = fake_env.boinc_dir / "account_einsteinathome_org.xml"
    root = ET.fromstring(account_file.read_text())
    assert root.findtext(".//project_preferences/resource_share") == "250"
    # Other project untouched.
    other = (fake_env.boinc_dir / "account_boinc_bakerlab_org_rosetta.xml").read_text()
    assert "<resource_share>50</resource_share>" in other

    invalid = client.put("/api/projects/share", json={"project_url": EINSTEIN, "resource_share": 0})
    assert invalid.status_code == 422
    missing_file = client.post("/api/projects/attach", json={"mode": "weak_key", "project_url": "https://noaccount.example.org/", "weak_key": "d" * 32})
    assert missing_file.status_code == 200
    no_file = client.put("/api/projects/share", json={"project_url": "https://noaccount.example.org/", "resource_share": 10})
    assert no_file.status_code == 404
    assert _error(no_file)["code"] == "account_file_not_found"


def test_task_actions(client):
    def categories():
        tasks = client.get("/api/dashboard").json()["tasks"]
        return {t["name"]: t["category"] for t in tasks}

    assert categories()["einstein_O3AS_20261220_0001"] == "running"
    r = client.post(
        "/api/tasks/action",
        json={"project_url": EINSTEIN, "name": "einstein_O3AS_20261220_0001", "action": "suspend"},
    )
    assert r.status_code == 200
    assert categories()["einstein_O3AS_20261220_0001"] == "suspended"

    r = client.post(
        "/api/tasks/action",
        json={"project_url": EINSTEIN, "name": "einstein_O3AS_20261220_0001", "action": "resume"},
    )
    assert r.status_code == 200
    assert categories()["einstein_O3AS_20261220_0001"] == "running"

    r = client.post(
        "/api/tasks/action",
        json={"project_url": ROSETTA, "name": "rosetta_cd_0003", "action": "abort"},
    )
    assert r.status_code == 200
    assert "rosetta_cd_0003" not in categories()

    unknown = client.post(
        "/api/tasks/action",
        json={"project_url": ROSETTA, "name": "does_not_exist", "action": "suspend"},
    )
    assert unknown.status_code == 400
    assert _error(unknown)["code"] == "task_action_failed"
    bad = client.post("/api/tasks/action", json={"project_url": ROSETTA, "name": "x", "action": "nuke"})
    assert bad.status_code == 422


def test_run_mode_manual_pause(client, fake_env):
    r = client.post("/api/run-mode", json={"mode": "never"})
    assert r.status_code == 200
    assert r.json()["mode"] == "never"
    assert fake_env.state.cc_status["task_mode"] == 3
    settings = client.get("/api/settings").json()
    assert settings["automation"]["manual_pause"] is True
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["cc_status"]["task_mode"] == 3
    assert dashboard["automation"]["manual_pause"] is True

    r = client.post("/api/run-mode", json={"mode": "auto"})
    assert r.status_code == 200
    assert fake_env.state.cc_status["task_mode"] == 2
    assert client.get("/api/settings").json()["automation"]["manual_pause"] is False
    bad = client.post("/api/run-mode", json={"mode": "always"})
    assert bad.status_code == 422


def test_settings_compute_gpu_and_validation(client, fake_env):
    initial = client.get("/api/settings").json()
    assert initial["ncpus"] == 4
    assert initial["gpu_available"] is False
    assert initial["gpus"] == []
    assert initial["prefs"]["compute_mode"] == "always"
    assert initial["prefs"]["max_cpu_cores"] == 4
    assert initial["ui"]["theme"] == "dark"
    assert initial["ui"]["language"] == "it"

    gpu_rejected = client.put("/api/settings/compute", json=compute_payload(gpu_enabled=True))
    assert gpu_rejected.status_code == 409
    assert _error(gpu_rejected)["code"] == "gpu_unavailable"

    payload = compute_payload(
        cpu_usage_limit=75,
        max_cpu_cores=3,
        ram_max_pct=65,
        disk_max_used_pct=80,
        disk_max_used_gb=25,
        disk_min_free_gb=1,
        compute_mode="idle_only",
        schedule_enabled=True,
        start_hour=22,
        end_hour=6,
        net_schedule_enabled=True,
        net_start_hour=23,
        net_end_hour=5,
        max_upload_kbps=500,
        max_download_kbps=1000,
        daily_xfer_limit_mb=200,
        daily_xfer_period_days=2,
        idle_cpu_threshold_pct=30,
        idle_wait_seconds=120,
        temp_limit_c=75,
    )
    saved = client.put("/api/settings/compute", json=payload)
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert data["prefs"]["compute_mode"] == "idle_only"
    assert data["prefs"]["cpu_usage_limit"] == 75.0
    assert data["prefs"]["max_cpu_cores"] == 3
    assert data["prefs"]["ram_max_pct"] == 65.0
    assert data["prefs"]["schedule_enabled"] is True
    assert data["prefs"]["start_hour"] == 22.0
    assert data["prefs"]["end_hour"] == 6.0
    assert data["prefs"]["max_upload_kbps"] == 500.0
    assert data["automation"]["idle_only"] is True
    assert data["automation"]["idle_cpu_threshold_pct"] == 30
    assert data["automation"]["idle_wait_seconds"] == 120
    assert data["automation"]["temp_limit_c"] == 75.0

    prefs = fake_env.state.prefs
    assert prefs["run_if_user_active"] == 0
    assert prefs["max_ncpus_pct"] == 75.0
    assert prefs["ram_max_used_busy_pct"] == 65.0
    assert prefs["disk_max_used_pct"] == 80.0
    assert prefs["start_hour"] == 22.0 and prefs["end_hour"] == 6.0
    assert prefs["net_start_hour"] == 23.0 and prefs["net_end_hour"] == 5.0
    assert prefs["max_bytes_sec_up"] == 500 * 1024.0
    assert prefs["max_bytes_sec_down"] == 1000 * 1024.0
    assert prefs["run_gpu_if_user_active"] == 0
    assert fake_env.state.cc_status["gpu_mode"] == 3

    too_many = client.put("/api/settings/compute", json=compute_payload(max_cpu_cores=9))
    assert too_many.status_code == 422
    assert _error(too_many)["code"] == "validation_error"
    bad_temp = client.put("/api/settings/compute", json=compute_payload(temp_limit_c=20))
    assert bad_temp.status_code == 422
    bad_mode = client.put("/api/settings/compute", json=compute_payload(compute_mode="turbo"))
    assert bad_mode.status_code == 422
    bad_json = client.put("/api/settings/compute", content="not json", headers={"content-type": "application/json"})
    assert bad_json.status_code == 422

    # GPU becomes available on the host: detection + opt-in.
    fake_env.state.host["gpus"] = [{"type": "cuda", "name": "NVIDIA GeForce RTX 4060", "count": 1}]
    gpu_settings = client.get("/api/settings").json()
    assert gpu_settings["gpu_available"] is True
    assert gpu_settings["gpus"][0]["name"] == "NVIDIA GeForce RTX 4060"
    assert gpu_settings["gpus"][0]["count"] == 1
    enabled = client.put("/api/settings/compute", json=compute_payload(gpu_enabled=True))
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["prefs"]["gpu_enabled"] is True
    assert fake_env.state.prefs["run_gpu_if_user_active"] == 1
    assert fake_env.state.cc_status["gpu_mode"] == 2


def test_idle_and_thermal_automation(service, fake_env):
    svc = service
    now = int(time.time())

    def seed(data):
        data["automation"].update(
            {
                "idle_only": True,
                "idle_cpu_threshold_pct": 20,
                "idle_wait_seconds": 10,
                "temp_limit_c": 0,
            }
        )
        data["history"] = [
            {"t": now - 9, "cpu_pct": 80.0, "ram_pct": 40.0, "ram_used_bytes": 0, "ram_total_bytes": 0, "temp_c": 45.0},
            {"t": now - 1, "cpu_pct": 85.0, "ram_pct": 40.0, "ram_used_bytes": 0, "ram_total_bytes": 0, "temp_c": 45.0},
        ]

    svc.store.mutate(seed)
    svc.tick()
    state = svc.store.snapshot()
    assert "idle" in state["holds"]
    assert state["managed_pause"] is True
    assert fake_env.state.cc_status["task_mode"] == 3
    assert fake_env.state.cc_status["task_mode_perm"] == 3

    # Running a tick again keeps the hold without sending a conflicting command.
    svc.tick()
    assert "idle" in svc.store.snapshot()["holds"]
    assert fake_env.state.cc_status["task_mode"] == 3

    # Switching compute mode to always clears the hold and resumes BOINC.
    saved = svc.set_compute_settings(
        compute_payload(
            compute_mode="always",
            max_cpu_cores=4,
            cpu_usage_limit=100,
            ram_max_pct=60,
            idle_cpu_threshold_pct=20,
            idle_wait_seconds=60,
            temp_limit_c=0,
        )
    )
    assert saved["automation"]["idle_only"] is False
    state = svc.store.snapshot()
    assert state["holds"] == []
    assert state["managed_pause"] is False
    assert fake_env.state.cc_status["task_mode"] == 2

    # Thermal hold with 3 C hysteresis.
    svc.store.mutate(lambda d: d["automation"].update({"temp_limit_c": 40.0}))
    svc.tick()
    state = svc.store.snapshot()
    assert "thermal" in state["holds"]
    assert state["managed_pause"] is True
    assert fake_env.state.cc_status["task_mode"] == 3

    sensor = fake_env.sysroot / "class" / "thermal" / "thermal_zone0" / "temp"
    sensor.write_text("38000\n")  # 38 C > 37 C (limit - hysteresis): still paused
    svc.tick()
    assert "thermal" in svc.store.snapshot()["holds"]
    assert fake_env.state.cc_status["task_mode"] == 3

    sensor.write_text("36000\n")  # 36 C <= 37 C: release
    svc.tick()
    state = svc.store.snapshot()
    assert state["holds"] == []
    assert state["managed_pause"] is False
    assert fake_env.state.cc_status["task_mode"] == 2


def test_notifications_events_and_prefs(client, fake_env):
    assert client.get("/api/dashboard").json()["connected"] is True  # baseline
    assert client.get("/api/notifications").json()["events"] == []

    fake_env.state.old_results.append(
        {
            "project_url": ROSETTA,
            "result_name": "rosetta_fresh_0042",
            "app_name": "rosetta",
            "exit_status": 0,
            "completed_time": int(time.time()),
        }
    )
    assert client.get("/api/dashboard").status_code == 200
    events = client.get("/api/notifications").json()["events"]
    assert len(events) == 1
    assert events[0]["type"] == "task_completed"
    assert events[0]["task_name"] == "rosetta_fresh_0042"
    assert events[0]["project_name"] == "Rosetta@home"

    patched = client.patch("/api/settings/notifications", json={"task_completed": False, "project_stuck": True})
    assert patched.status_code == 200
    assert patched.json()["notification_prefs"]["task_completed"] is False
    assert client.get("/api/notifications").json()["prefs"]["task_completed"] is False

    bad = client.patch("/api/settings/notifications", json={"unknown": True})
    assert bad.status_code == 422
    empty = client.patch("/api/settings/notifications", json={})
    assert empty.status_code == 422


def test_ui_settings_and_export_import(client, fake_env):
    ui = client.patch("/api/settings/ui", json={"theme": "light", "language": "en"})
    assert ui.status_code == 200
    assert ui.json()["ui"]["theme"] == "light"
    assert client.patch("/api/settings/ui", json={"theme": "neon"}).status_code == 422
    assert client.patch("/api/settings/ui", json={}).status_code == 422

    payload = compute_payload(
        cpu_usage_limit=70,
        max_cpu_cores=3,
        ram_max_pct=55,
        compute_mode="idle_only",
        idle_cpu_threshold_pct=30,
        idle_wait_seconds=90,
        temp_limit_c=70,
    )
    assert client.put("/api/settings/compute", json=payload).status_code == 200
    assert client.patch("/api/settings/notifications", json={"task_error": False}).status_code == 200

    exported = client.get("/api/config/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    config = exported.json()
    assert config["schema"] == "boinc-umbrel-config"
    assert config["version"] == 1
    assert config["app_version"] == "0.1.0"
    assert config["ui"] == {"theme": "light", "language": "en"}
    assert config["compute"]["compute_mode"] == "idle_only"
    assert config["compute"]["cpu_usage_limit"] == 70.0
    assert config["compute"]["max_cpu_cores"] == 3
    assert config["automation"]["idle_cpu_threshold_pct"] == 30
    assert config["notification_prefs"]["task_error"] is False
    raw_export = json.dumps(config).lower()
    assert "password" not in raw_export
    assert "authenticator" not in raw_export
    assert fake_env.state.password not in raw_export

    # Change everything, then import the exported configuration back.
    assert client.put(
        "/api/settings/compute",
        json=compute_payload(compute_mode="always", max_cpu_cores=4, cpu_usage_limit=100, ram_max_pct=60),
    ).status_code == 200
    assert client.patch("/api/settings/ui", json={"theme": "dark", "language": "it"}).status_code == 200
    assert client.patch("/api/settings/notifications", json={"task_error": True}).status_code == 200

    imported = client.post("/api/config/import", json=config)
    assert imported.status_code == 200, imported.text
    settings = imported.json()["settings"]
    assert settings["prefs"]["compute_mode"] == "idle_only"
    assert settings["prefs"]["cpu_usage_limit"] == 70.0
    assert settings["prefs"]["max_cpu_cores"] == 3
    assert settings["ui"]["theme"] == "light"
    assert settings["ui"]["language"] == "en"
    assert settings["notification_prefs"]["task_error"] is False
    assert settings["automation"]["idle_cpu_threshold_pct"] == 30
    assert settings["automation"]["idle_wait_seconds"] == 90
    assert settings["automation"]["temp_limit_c"] == 70.0
    assert fake_env.state.prefs["cpu_usage_limit"] == 70.0

    # Importing never writes account data or other struct fields.
    tampered = dict(config)
    tampered["authenticator"] = "should-be-ignored"
    assert client.post("/api/config/import", json=tampered).status_code == 200
    assert client.post("/api/config/import", json={"schema": "other", "version": 1}).status_code == 422
    invalid_compute = dict(config)
    invalid_compute["compute"] = dict(config["compute"], cpu_usage_limit=0)
    bad = client.post("/api/config/import", json=invalid_compute)
    assert bad.status_code == 422
    # UI settings were not changed by the failed import (still from the last good import).
    assert client.get("/api/settings").json()["ui"]["theme"] == "light"


def test_updates_endpoint(client):
    svc = client.app.state.service
    calls = []

    def newer(url, headers):
        calls.append(url)
        return 200, {
            "tag_name": "v0.2.0",
            "name": "BOINC Umbrel 0.2.0",
            "body": "## Novità\n- Nuova dashboard\n- Fix wizard",
            "html_url": "https://github.com/dany123/boinc-umbrel/releases/tag/v0.2.0",
            "published_at": "2026-12-20T10:00:00Z",
            "prerelease": False,
        }

    svc.updates.fetcher = newer
    r = client.get("/api/updates?force=true")
    assert r.status_code == 200
    data = r.json()
    assert data["update_available"] is True
    assert data["current_version"] == "0.1.0"
    assert data["latest_version"] == "0.2.0"
    assert "Nuova dashboard" in data["changelog"]
    assert data["release_url"].endswith("/v0.2.0")
    assert len(calls) == 1
    # Cached by default.
    assert client.get("/api/updates").json()["latest_version"] == "0.2.0"
    assert len(calls) == 1

    svc.updates.fetcher = lambda url, headers: (
        200,
        {"tag_name": "v0.1.0", "name": "v0.1.0", "body": "", "html_url": "https://example.test", "prerelease": False},
    )
    same = client.get("/api/updates?force=true").json()
    assert same["update_available"] is False
    assert same["latest_version"] == "0.1.0"

    svc.updates.fetcher = lambda url, headers: (404, {})
    none = client.get("/api/updates?force=true").json()
    assert none["update_available"] is False
    assert none["no_releases"] is True


def test_offline_client_behaviour(client, fake_env):
    fake_env.server.stop()
    dashboard = client.get("/api/dashboard")
    assert dashboard.status_code == 200
    data = dashboard.json()
    assert data["connected"] is False
    assert data["error"]["code"] in ("client_unavailable", "client_timeout")
    assert data["projects"] == []
    assert "automation" in data

    for path in ("/api/settings", "/api/logs"):
        response = client.get(path)
        assert response.status_code == 503
        assert _error(response)["code"] == "client_unavailable"
    attach = client.post("/api/projects/attach", json={"mode": "weak_key", "project_url": ROSETTA, "weak_key": "a" * 32})
    assert attach.status_code == 503

    catalog = client.get("/api/projects/catalog").json()
    assert catalog["source"] == "bundled"
    assert len(catalog["projects"]) >= 20
    assert any(p["name"] == "World Community Grid" for p in catalog["projects"])
    assert client.get("/api/health").status_code == 200


def test_errors_and_payload_limit(client):
    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404
    assert _error(missing)["code"] == "not_found"
    bad = client.post("/api/projects/action", json=[])
    assert bad.status_code == 422
    assert _error(bad)["code"] == "validation_error"
    huge = client.post("/api/projects/attach", content=b"x" * 1_100_000, headers={"content-type": "application/json"})
    assert huge.status_code == 413
    assert _error(huge)["code"] == "payload_too_large"


def test_background_lifespan_starts_and_stops(fake_env):
    from dataclasses import replace

    settings = replace(fake_env.settings, background=True, sample_interval=1.0)
    app = create_app(settings)
    app.state.service.updates.fetcher = lambda url, headers: (404, {})
    with TestClient(app) as test_client:
        assert test_client.get("/api/health").status_code == 200
        deadline = time.time() + 5
        state = app.state.service.store.snapshot()
        stat_file = fake_env.proc / "stat"
        tick = 0
        while time.time() < deadline and not state["history"]:
            tick += 1
            # A real /proc/stat keeps changing; make the fixture change too.
            stat_file.write_text(f"cpu  {100 + tick * 10} 0 50 {850 + tick * 10} 0 0 0 0 0 0\n")
            time.sleep(0.05)
            state = app.state.service.store.snapshot()
        assert len(state["history"]) >= 1, state
        assert state["history"][-1]["cpu_pct"] is not None
        assert state["history"][-1]["ram_pct"] == 50.0
    # After shutdown, the app can still be created and health stays OK.
    assert app.state.service.dashboard()["connected"] is True
