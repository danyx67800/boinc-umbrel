"""BOINC computing preferences: validation, XML generation and normalization."""

from __future__ import annotations

from typing import Any, Dict
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .errors import ApiError

# BOINC modes in cc_status / set_*_mode RPC replies.
RUN_MODE_ALWAYS = 1
RUN_MODE_AUTO = 2
RUN_MODE_NEVER = 3
RUN_MODE_RESTORE = 4

# Error returned by polling RPCs while an async operation is running.
ERR_IN_PROGRESS = -204


def _invalid(field: str, reason: str) -> ApiError:
    return ApiError(
        422,
        "validation_error",
        f"Invalid value for {field}: {reason}",
        fields={field: reason},
    )


def _number(
    data: Dict[str, Any],
    field: str,
    *,
    minimum: float,
    maximum: float,
    integer: bool = False,
    default: Any = None,
) -> Any:
    raw = data.get(field, default)
    if raw is None:
        raise _invalid(field, "required")
    if isinstance(raw, bool):
        raise _invalid(field, "not_a_number")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise _invalid(field, "not_a_number") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise _invalid(field, "not_a_number")
    if value < minimum or value > maximum:
        raise _invalid(field, "out_of_range")
    if integer:
        if not value.is_integer():
            raise _invalid(field, "not_an_integer")
        return int(value)
    return round(value, 4)


def _boolean(data: Dict[str, Any], field: str, *, default: bool = False) -> bool:
    raw = data.get(field, default)
    if not isinstance(raw, bool):
        raise _invalid(field, "not_a_boolean")
    return raw


def validate_compute_settings(payload: Dict[str, Any], ncpus: int) -> Dict[str, Any]:
    """Validate the panel's compute settings payload.

    Returns a clean, normalized dict. Raises ApiError(422) on invalid input.
    """
    if not isinstance(payload, dict):
        raise ApiError(422, "validation_error", "Request body must be an object")

    ncpus = max(1, int(ncpus))
    result: Dict[str, Any] = {}
    result["cpu_usage_limit"] = _number(payload, "cpu_usage_limit", minimum=1, maximum=100)
    result["max_cpu_cores"] = _number(
        payload, "max_cpu_cores", minimum=1, maximum=ncpus, integer=True
    )
    result["ram_max_pct"] = _number(payload, "ram_max_pct", minimum=10, maximum=100)
    result["disk_max_used_pct"] = _number(payload, "disk_max_used_pct", minimum=5, maximum=100)
    result["disk_max_used_gb"] = _number(payload, "disk_max_used_gb", minimum=0, maximum=100000)
    result["disk_min_free_gb"] = _number(payload, "disk_min_free_gb", minimum=0, maximum=100000)

    compute_mode = payload.get("compute_mode", "always")
    if compute_mode not in ("always", "idle_only"):
        raise _invalid("compute_mode", "invalid_choice")
    result["compute_mode"] = compute_mode

    schedule_enabled = _boolean(payload, "schedule_enabled", default=False)
    result["schedule_enabled"] = schedule_enabled
    start_hour = _number(payload, "start_hour", minimum=0, maximum=24, default=0)
    end_hour = _number(payload, "end_hour", minimum=0, maximum=24, default=0)
    net_start_hour = _number(payload, "net_start_hour", minimum=0, maximum=24, default=0)
    net_end_hour = _number(payload, "net_end_hour", minimum=0, maximum=24, default=0)
    if schedule_enabled:
        if start_hour == end_hour:
            raise _invalid("start_hour", "schedule_empty")
        net_enabled = _boolean(payload, "net_schedule_enabled", default=False)
        result["net_schedule_enabled"] = net_enabled
        if net_enabled and net_start_hour == net_end_hour:
            raise _invalid("net_start_hour", "schedule_empty")
    else:
        start_hour = 0.0
        end_hour = 0.0
        result["net_schedule_enabled"] = False
        net_start_hour = 0.0
        net_end_hour = 0.0
    result["start_hour"] = start_hour
    result["end_hour"] = end_hour
    result["net_start_hour"] = net_start_hour
    result["net_end_hour"] = net_end_hour

    result["max_upload_kbps"] = _number(payload, "max_upload_kbps", minimum=0, maximum=10_000_000)
    result["max_download_kbps"] = _number(payload, "max_download_kbps", minimum=0, maximum=10_000_000)
    result["daily_xfer_limit_mb"] = _number(payload, "daily_xfer_limit_mb", minimum=0, maximum=10_000_000)
    daily_days = _number(payload, "daily_xfer_period_days", minimum=0, maximum=3650, integer=True)
    if result["daily_xfer_limit_mb"] > 0 and daily_days < 1:
        raise _invalid("daily_xfer_period_days", "out_of_range")
    if result["daily_xfer_limit_mb"] == 0:
        daily_days = 0
    result["daily_xfer_period_days"] = daily_days

    result["gpu_enabled"] = _boolean(payload, "gpu_enabled", default=False)
    return result


def build_global_prefs_xml(settings: Dict[str, Any], ncpus: int) -> str:
    """Build a complete global_preferences override document from clean settings."""
    ncpus = max(1, int(ncpus))
    cores = int(settings["max_cpu_cores"])
    max_ncpus_pct = 100.0 if cores >= ncpus else min(100.0, (cores / ncpus) * 100.0 + 1e-6)
    run_if_user_active = 0 if settings["compute_mode"] == "idle_only" else 1
    gpu_flag = 1 if settings["gpu_enabled"] else 0
    values = [
        ("run_on_batteries", "0"),
        ("run_if_user_active", str(run_if_user_active)),
        ("run_gpu_if_user_active", str(gpu_flag)),
        ("suspend_if_no_recent_input", "0.000000"),
        ("start_hour", f"{float(settings['start_hour']):.4f}"),
        ("end_hour", f"{float(settings['end_hour']):.4f}"),
        ("net_start_hour", f"{float(settings['net_start_hour']):.4f}"),
        ("net_end_hour", f"{float(settings['net_end_hour']):.4f}"),
        ("leave_apps_in_memory", "0"),
        ("confirm_before_connecting", "0"),
        ("work_buf_min_days", "0.100000"),
        ("work_buf_additional_days", "0.500000"),
        ("max_ncpus_pct", f"{max_ncpus_pct:.4f}"),
        ("cpu_scheduling_period_minutes", "60.000000"),
        ("disk_interval", "60.000000"),
        ("disk_max_used_gb", f"{float(settings['disk_max_used_gb']):.4f}"),
        ("disk_max_used_pct", f"{float(settings['disk_max_used_pct']):.4f}"),
        ("disk_min_free_gb", f"{float(settings['disk_min_free_gb']):.4f}"),
        ("vm_max_used_pct", "75.000000"),
        (
            "ram_max_used_busy_pct",
            f"{float(settings['ram_max_pct']):.4f}",
        ),
        (
            "ram_max_used_idle_pct",
            f"{float(settings['ram_max_pct']):.4f}",
        ),
        ("idle_time_to_run", "3.000000"),
        ("max_bytes_sec_up", f"{float(settings['max_upload_kbps']) * 1024.0:.4f}"),
        ("max_bytes_sec_down", f"{float(settings['max_download_kbps']) * 1024.0:.4f}"),
        ("cpu_usage_limit", f"{float(settings['cpu_usage_limit']):.4f}"),
        ("daily_xfer_limit_mb", f"{float(settings['daily_xfer_limit_mb']):.4f}"),
        ("daily_xfer_period_days", str(int(settings["daily_xfer_period_days"]))),
    ]
    lines = ["<global_preferences>"]
    for tag, value in values:
        lines.append(f"   <{tag}>{escape(value)}</{tag}>")
    lines.append("</global_preferences>")
    return "\n".join(lines)


def _f(prefs: ET.Element, tag: str, default: float = 0.0) -> float:
    raw = prefs.findtext(tag)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _b(prefs: ET.Element, tag: str, default: bool = False) -> bool:
    raw = prefs.findtext(tag)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes")


def _flag_or_int(prefs: ET.Element, tag: str, default: float = 0.0) -> bool:
    child = prefs.find(tag)
    if child is None:
        return False
    raw = (child.text or "").strip()
    if raw == "":
        return True
    try:
        return float(raw) != 0.0
    except ValueError:
        return raw.lower() in ("true", "yes")


def prefs_element(root: ET.Element) -> ET.Element:
    if root.tag == "global_preferences":
        return root
    found = root.find("global_preferences")
    return found if found is not None else ET.Element("global_preferences")


def normalize_prefs(root: ET.Element, ncpus: int) -> Dict[str, Any]:
    """Convert BOINC working/override prefs to the panel's settings model."""
    prefs = prefs_element(root)
    ncpus = max(1, int(ncpus))
    pct = _f(prefs, "max_ncpus_pct", 0.0)
    if pct <= 0.01 or pct >= 100.0:
        cores = ncpus
    else:
        cores = int(ncpus * pct / 100.0 + 1e-6)
        cores = max(1, min(ncpus, cores))
    start_hour = _f(prefs, "start_hour", 0.0)
    end_hour = _f(prefs, "end_hour", 0.0)
    net_start = _f(prefs, "net_start_hour", 0.0)
    net_end = _f(prefs, "net_end_hour", 0.0)
    schedule_enabled = not (start_hour == end_hour)
    net_schedule_enabled = schedule_enabled and not (net_start == net_end) and not (
        net_start == 0 and net_end == 0
    )
    run_if_user_active = _flag_or_int(prefs, "run_if_user_active", 1.0) if prefs.find("run_if_user_active") is not None else True
    gpu_enabled = _flag_or_int(prefs, "run_gpu_if_user_active", 0.0)
    ram_busy = _f(prefs, "ram_max_used_busy_pct", 50.0)
    ram_idle = _f(prefs, "ram_max_used_idle_pct", 90.0)
    # The panel exposes a single RAM limit; when BOINC values differ (for
    # example defaults), show the tighter idle value unless an override is in use.
    disk_min_free = _f(prefs, "disk_min_free_gb", 0.1)
    return {
        "cpu_usage_limit": _clamp(_f(prefs, "cpu_usage_limit", 100.0) or 100.0, 1, 100),
        "max_cpu_cores": cores,
        "ncpus": ncpus,
        "ram_max_pct": _clamp(min(ram_busy, ram_idle) if ram_busy and ram_idle else (ram_idle or ram_busy), 10, 100),
        "disk_max_used_pct": _clamp(_f(prefs, "disk_max_used_pct", 90.0) or 90.0, 5, 100),
        "disk_max_used_gb": max(0.0, _f(prefs, "disk_max_used_gb", 0.0)),
        "disk_min_free_gb": _clamp(disk_min_free, 0, 100000),
        "compute_mode": "always" if run_if_user_active else "idle_only",
        "schedule_enabled": schedule_enabled,
        "start_hour": _clamp(start_hour, 0, 24),
        "end_hour": _clamp(end_hour, 0, 24),
        "net_schedule_enabled": net_schedule_enabled,
        "net_start_hour": _clamp(net_start, 0, 24),
        "net_end_hour": _clamp(net_end, 0, 24),
        "max_upload_kbps": max(0.0, _f(prefs, "max_bytes_sec_up", 0.0) / 1024.0),
        "max_download_kbps": max(0.0, _f(prefs, "max_bytes_sec_down", 0.0) / 1024.0),
        "daily_xfer_limit_mb": max(0.0, _f(prefs, "daily_xfer_limit_mb", 0.0)),
        "daily_xfer_period_days": max(0, int(_f(prefs, "daily_xfer_period_days", 0.0))),
        "gpu_enabled": gpu_enabled,
    }


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
