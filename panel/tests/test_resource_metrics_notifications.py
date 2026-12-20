from __future__ import annotations

import os
import stat
import xml.etree.ElementTree as ET

import pytest

from app.resource_share import ResourceShareError, find_account_file, update_resource_share_file
from app.security import canonicalize_url, validate_project_url
from app.system_metrics import SystemMetrics, ThermalReader


def _account(path, url, inner=""):
    path.write_text(
        f"<account>\n    <master_url>{url}</master_url>\n    <authenticator>{'ab' * 16}</authenticator>\n"
        f"{inner}</account>\n",
        encoding="utf-8",
    )


def test_update_resource_share_inserts_replaces_and_preserves_other_files(tmp_path):
    boinc = tmp_path / "boinc"
    boinc.mkdir()
    _account(boinc / "account_a.xml", "https://a.example/", "<project_preferences>\n</project_preferences>\n")
    _account(boinc / "account_b.xml", "https://b.example/", "<project_preferences>\n    <resource_share>100</resource_share>\n    <no_cpu>0</no_cpu>\n</project_preferences>\n")
    _account(boinc / "account_c.xml", "https://c.example/")
    os.chmod(boinc / "account_b.xml", 0o600)

    assert find_account_file(boinc, "https://a.example").name == "account_a.xml"

    update_resource_share_file(boinc, "https://a.example/", 42)
    root = ET.fromstring((boinc / "account_a.xml").read_text())
    assert root.findtext(".//project_preferences/resource_share") == "42"

    update_resource_share_file(boinc, "https://b.example", 250)
    root_b = ET.fromstring((boinc / "account_b.xml").read_text())
    assert root_b.findtext(".//project_preferences/resource_share") == "250"
    assert root_b.findtext(".//project_preferences/no_cpu") == "0"
    assert stat.S_IMODE((boinc / "account_b.xml").stat().st_mode) == 0o600

    update_resource_share_file(boinc, "https://c.example/", 7)
    root_c = ET.fromstring((boinc / "account_c.xml").read_text())
    assert root_c.findtext(".//project_preferences/resource_share") == "7"

    with pytest.raises(ResourceShareError) as exc:
        update_resource_share_file(boinc, "https://missing.example/", 10)
    assert exc.value.code == "account_file_not_found"
    with pytest.raises(ResourceShareError):
        update_resource_share_file(boinc, "https://a.example/", 0)


def test_metric_cpu_and_memory_parsing(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    stat_file = proc / "stat"
    stat_file.write_text("cpu  100 0 50 850 0 0 0 0 0 0\ncpu0 1 1 1 1\n", encoding="utf-8")
    (proc / "meminfo").write_text(
        "MemTotal:       1000 kB\nMemFree:         100 kB\nMemAvailable:    400 kB\n",
        encoding="utf-8",
    )
    metrics = SystemMetrics(proc)
    assert metrics.sample_cpu_pct() is None  # first sample is a baseline
    # Busy goes from 150 to 250 (+100), idle stays 850 => total +100 => 100% busy.
    stat_file.write_text("cpu  200 0 50 850 0 0 0 0 0 0\n", encoding="utf-8")
    assert metrics.sample_cpu_pct() == 100.0
    # Busy stays 250, idle grows by 100 => 0% busy.
    stat_file.write_text("cpu  200 0 50 950 0 0 0 0 0 0\n", encoding="utf-8")
    assert metrics.sample_cpu_pct() == 0.0
    mem = metrics.sample_memory()
    assert mem["ram_total_bytes"] == 1000 * 1024
    assert mem["ram_used_bytes"] == 600 * 1024
    assert mem["ram_pct"] == 60.0


def test_metrics_gracefully_handle_missing_files(tmp_path):
    metrics = SystemMetrics(tmp_path / "does-not-exist")
    sample = metrics.sample()
    assert sample["cpu_pct"] is None
    assert sample["ram_pct"] is None
    assert sample["ram_total_bytes"] == 0


def test_thermal_reader_filters_and_scales(tmp_path):
    root = tmp_path / "sys"
    zone = root / "class" / "thermal" / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("x86_pkg_temp\n")
    (zone / "temp").write_text("47500\n")
    wifi = root / "class" / "thermal" / "thermal_zone1"
    wifi.mkdir(parents=True)
    (wifi / "type").write_text("iwlwifi_1\n")
    (wifi / "temp").write_text("99000\n")
    hwmon = root / "class" / "hwmon" / "hwmon0"
    hwmon.mkdir(parents=True)
    (hwmon / "name").write_text("k10temp\n")
    (hwmon / "temp1_input").write_text("52000\n")
    (hwmon / "temp1_label").write_text("Tctl\n")
    (hwmon / "temp2_input").write_text("25000\n")
    (hwmon / "temp2_label").write_text("Tccd1\n")

    reading = ThermalReader(root).read()
    assert reading["available"] is True
    assert reading["max_c"] == 52.0
    assert len(reading["sensors"]) == 3
    names = [s["name"] for s in reading["sensors"]]
    assert all("iwlwifi" not in n for n in names)

    empty = ThermalReader(tmp_path / "empty").read()
    assert empty["available"] is False
    assert empty["max_c"] is None
    assert empty["reason"] == "no_sensors"


def test_url_validation_blocks_unsafe_targets():
    assert validate_project_url("https://BOINC.Bakerlab.org/rosetta") == "https://boinc.bakerlab.org/rosetta/"
    for bad in (
        "http://boinc.bakerlab.org/rosetta/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://192.168.1.10/",
        "https://printer.local/",
        "https://user:pass@example.org/",
        "https://example.org/?x=1",
        "javascript:alert(1)",
    ):
        with pytest.raises(Exception):
            validate_project_url(bad)
    assert canonicalize_url("https://EXAMPLE.org") == "https://example.org/"
