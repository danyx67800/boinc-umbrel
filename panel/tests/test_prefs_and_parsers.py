from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.boinc_parsers import (
    parse_cc_status,
    parse_host_info,
    parse_messages,
    parse_old_results,
    parse_project_status,
    parse_projects_catalog,
    parse_results,
    parse_versions,
)
from app.boinc_rpc import BoincAuthError, BoincRPCClient, RpcConnection
from app.errors import ApiError
from app.prefs import build_global_prefs_xml, normalize_prefs, validate_compute_settings
from tests.fake_boinc import FakeBoincServer, FakeBoincState

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load(name: str) -> ET.Element:
    return ET.fromstring((FIXTURES / name).read_text(encoding="utf-8"))


def test_real_cc_status_fixture():
    status = parse_cc_status(_load("cc_status.xml"))
    assert status["task_mode"] == 2
    assert status["task_mode_perm"] == 2
    assert status["gpu_mode"] == 2
    assert status["disallow_attach"] is False
    assert status["max_event_log_lines"] == 2000


def test_real_host_info_fixture():
    host = parse_host_info(_load("host_info.xml"))
    assert host["ncpus"] == 4
    assert host["memory_bytes"] > 5_000_000_000
    assert host["gpu_available"] is False
    assert host["gpu_count"] == 0
    assert host["gpus"] == []


def test_real_prefs_fixture_normalized():
    prefs = normalize_prefs(_load("prefs_working.xml"), 4)
    assert prefs["cpu_usage_limit"] == 100.0
    assert prefs["max_cpu_cores"] == 4
    assert prefs["compute_mode"] == "always"
    assert prefs["schedule_enabled"] is False
    assert prefs["ram_max_pct"] == 50.0
    assert prefs["disk_max_used_pct"] == 90.0
    assert prefs["gpu_enabled"] is False


def test_real_messages_fixture():
    messages = parse_messages(_load("messages.xml"))
    assert len(messages) > 10
    assert all("seqno" in m and "body" in m for m in messages)
    assert {m["level"] for m in messages} <= {"info", "warning", "error"}
    seqnos = [m["seqno"] for m in messages]
    assert seqnos == sorted(seqnos)


def test_empty_lists_from_real_fixtures():
    assert parse_project_status(_load("projects_empty.xml")) == []
    assert parse_results(_load("results_empty.xml")) == []


def test_bundled_project_catalog():
    root = ET.fromstring((Path(__file__).resolve().parents[1] / "data" / "projects_fallback.xml").read_text())
    entries = parse_projects_catalog(root)
    assert len(entries) >= 20
    names = {e["name"] for e in entries}
    assert "Rosetta@home" in names
    assert "World Community Grid" in names
    for entry in entries:
        assert entry["url"].startswith("http")
        assert entry["general_area"]
        assert entry["description"]


def test_versions_parse():
    root = ET.fromstring("<boinc_gui_rpc_reply><server_version><major>8</major><minor>0</minor><release>4</release></server_version></boinc_gui_rpc_reply>")
    assert parse_versions(root)["version"] == "8.0.4"


def test_old_results_sort_and_errors():
    root = ET.fromstring(
        "<boinc_gui_rpc_reply><old_results>"
        "<old_result><project_url>https://a/</project_url><result_name>r1</result_name><app_name>app</app_name><exit_status>0</exit_status><completed_time>100</completed_time></old_result>"
        "<old_result><project_url>https://a/</project_url><result_name>r2</result_name><app_name>app</app_name><exit_status>1</exit_status><completed_time>200</completed_time></old_result>"
        "</old_results></boinc_gui_rpc_reply>"
    )
    rows = parse_old_results(root)
    assert [r["result_name"] for r in rows] == ["r2", "r1"]
    assert rows[0]["exit_status"] == 1


def test_validate_compute_settings_and_xml_roundtrip():
    clean = validate_compute_settings(
        {
            "cpu_usage_limit": 75,
            "max_cpu_cores": 3,
            "ram_max_pct": 65,
            "disk_max_used_pct": 80,
            "disk_max_used_gb": 25,
            "disk_min_free_gb": 1,
            "compute_mode": "idle_only",
            "schedule_enabled": True,
            "start_hour": 22,
            "end_hour": 6,
            "net_schedule_enabled": True,
            "net_start_hour": 23,
            "net_end_hour": 5,
            "max_upload_kbps": 500,
            "max_download_kbps": 1000,
            "daily_xfer_limit_mb": 200,
            "daily_xfer_period_days": 2,
            "gpu_enabled": True,
        },
        4,
    )
    xml = build_global_prefs_xml(clean, 4)
    root = ET.fromstring(xml)
    assert root.findtext("run_if_user_active") == "0"
    assert float(root.findtext("max_ncpus_pct")) == pytest.approx(75.0, abs=1e-3)
    assert float(root.findtext("max_bytes_sec_down")) == 1024 * 1000
    assert float(root.findtext("max_bytes_sec_up")) == 1024 * 500
    assert root.findtext("run_gpu_if_user_active") == "1"
    assert root.findtext("daily_xfer_period_days") == "2"
    normalized = normalize_prefs(ET.fromstring(xml), 4)
    for key in ("cpu_usage_limit", "max_cpu_cores", "ram_max_pct", "disk_max_used_pct", "compute_mode", "gpu_enabled"):
        assert normalized[key] == clean[key]
    assert normalized["schedule_enabled"] is True
    assert normalized["start_hour"] == 22
    assert normalized["end_hour"] == 6
    assert normalized["net_schedule_enabled"] is True
    assert normalized["max_upload_kbps"] == pytest.approx(500)
    assert normalized["max_download_kbps"] == pytest.approx(1000)


def test_validate_compute_settings_rejects_bad_input():
    good = {
        "cpu_usage_limit": 50,
        "max_cpu_cores": 2,
        "ram_max_pct": 50,
        "disk_max_used_pct": 90,
        "disk_max_used_gb": 0,
        "disk_min_free_gb": 0.1,
        "compute_mode": "always",
        "schedule_enabled": False,
        "start_hour": 0,
        "end_hour": 0,
        "max_upload_kbps": 0,
        "max_download_kbps": 0,
        "daily_xfer_limit_mb": 0,
        "daily_xfer_period_days": 0,
        "gpu_enabled": False,
    }
    with pytest.raises(ApiError) as exc:
        validate_compute_settings({**good, "max_cpu_cores": 9}, 4)
    assert exc.value.code == "validation_error"
    with pytest.raises(ApiError):
        validate_compute_settings({**good, "cpu_usage_limit": 0}, 4)
    with pytest.raises(ApiError):
        validate_compute_settings({**good, "schedule_enabled": True, "start_hour": 5, "end_hour": 5}, 4)
    with pytest.raises(ApiError):
        validate_compute_settings({**good, "compute_mode": "turbo"}, 4)
    with pytest.raises(ApiError):
        validate_compute_settings({**good, "daily_xfer_limit_mb": 100, "daily_xfer_period_days": 0}, 4)


def test_rpc_client_auth_against_fake_server():
    state = FakeBoincState()
    server = FakeBoincServer(state).start()
    try:
        good = BoincRPCClient("127.0.0.1", server.port, state.password, timeout=2)
        assert good.ping() is True
        replies = good.batch(
            [
                ("versions", "<exchange_versions><major>8</major><minor>0</minor><release>0</release><name>BOINC Test</name></exchange_versions>"),
                ("cc", "<get_cc_status/>"),
            ]
        )
        assert parse_versions(replies["versions"])["version"] == "8.0.4"
        assert parse_cc_status(replies["cc"])["task_mode"] == 2

        bad = BoincRPCClient("127.0.0.1", server.port, "wrong-password", timeout=2)
        with pytest.raises(BoincAuthError):
            bad.batch([("cc", "<get_cc_status/>")])
        assert bad.ping() is False

        # One TCP connection must be used for auth1, auth2 and the request.
        import socket

        sock = socket.create_connection(("127.0.0.1", server.port), timeout=2)
        conn = RpcConnection(sock)
        conn.authenticate(state.password)
        root = conn.call("<get_cc_status/>")
        assert root.find("cc_status") is not None
        conn.close()
    finally:
        server.stop()


def test_rpc_client_unavailable():
    client = BoincRPCClient("127.0.0.1", 1, "x", timeout=0.2)
    assert client.ping() is False
    with pytest.raises(Exception):
        client.batch([("cc", "<get_cc_status/>")])
