"""Parsers for BOINC GUI RPC XML replies (BOINC 7.x/8.x formats)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_HTML_TAG = re.compile(r"<[^>]+>")


def _strip(value: Optional[str]) -> str:
    if value is None:
        return ""
    return _CTRL.sub("", value).strip()


def text_of(el: Optional[ET.Element], tag: str, default: str = "") -> str:
    if el is None:
        return default
    child = el.find(tag)
    if child is None:
        return default
    return _strip(child.text)


def int_of(el: Optional[ET.Element], tag: str, default: int = 0) -> int:
    raw = text_of(el, tag, "")
    if raw == "":
        return default
    try:
        return int(float(raw))
    except ValueError:
        return default


def float_of(el: Optional[ET.Element], tag: str, default: float = 0.0) -> float:
    raw = text_of(el, tag, "")
    if raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def bool_value(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on")


def flag(el: Optional[ET.Element], tag: str) -> bool:
    """BOINC boolean flags are empty elements (or 0/1) when true."""
    if el is None:
        return False
    child = el.find(tag)
    if child is None:
        return False
    raw = _strip(child.text)
    return raw == "" or bool_value(raw)


def _payload(root: ET.Element, tag: str) -> Optional[ET.Element]:
    """Return the named payload element from a reply wrapper."""
    if root.tag == tag:
        return root
    child = root.find(tag)
    if child is not None:
        return child
    return None


def parse_versions(root: ET.Element) -> Dict[str, Any]:
    el = root.find("server_version")
    if el is None:
        return {"major": 0, "minor": 0, "release": 0, "version": "unknown"}
    major = int_of(el, "major")
    minor = int_of(el, "minor")
    release = int_of(el, "release")
    return {
        "major": major,
        "minor": minor,
        "release": release,
        "version": f"{major}.{minor}.{release}",
    }


def parse_cc_status(root: ET.Element) -> Dict[str, Any]:
    el = root.find("cc_status")
    if el is None:
        return {}
    fields_int = (
        "network_status",
        "task_suspend_reason",
        "task_mode",
        "task_mode_perm",
        "gpu_suspend_reason",
        "gpu_mode",
        "gpu_mode_perm",
        "network_suspend_reason",
        "network_mode",
        "network_mode_perm",
        "max_event_log_lines",
    )
    data: Dict[str, Any] = {name: int_of(el, name) for name in fields_int}
    for name in (
        "ams_password_error",
        "disallow_attach",
        "simple_gui_only",
        "manager_must_quit",
    ):
        data[name] = bool_value(text_of(el, name, "0"))
    data["task_mode_delay"] = float_of(el, "task_mode_delay")
    data["gpu_mode_delay"] = float_of(el, "gpu_mode_delay")
    data["network_mode_delay"] = float_of(el, "network_mode_delay")
    return data


def _parse_gpus(host_el: ET.Element) -> List[Dict[str, Any]]:
    gpus: List[Dict[str, Any]] = []
    coprocs = host_el.find("coprocs")
    if coprocs is None:
        return gpus
    for child in list(coprocs):
        if not child.tag.startswith("coproc"):
            continue
        count = int_of(child, "count", 0)
        if count <= 0:
            count = 1 if child.find("count") is None and len(list(child)) else 0
        if count <= 0:
            continue
        name = text_of(child, "name") or child.tag.replace("coproc_", "").replace("_", " ").title()
        gpus.append(
            {
                "type": child.tag.replace("coproc_", ""),
                "name": name[:120],
                "count": count,
                "available_ram": int_of(child, "available_ram", 0),
                "have_opencl": bool_value(text_of(child, "have_opencl", "0")),
            }
        )
    return gpus


def parse_host_info(root: ET.Element) -> Dict[str, Any]:
    el = root.find("host_info") if root.tag != "host_info" else root
    if el is None:
        return {}
    gpus = _parse_gpus(el)
    gpu_count = sum(gpu["count"] for gpu in gpus)
    n_usable = int_of(el, "n_usable_coprocs", 0)
    return {
        "timezone": int_of(el, "timezone"),
        "domain_name": text_of(el, "domain_name"),
        "host_cpid": text_of(el, "host_cpid"),
        "ncpus": max(1, int_of(el, "p_ncpus", 1)),
        "vendor": text_of(el, "p_vendor"),
        "model": text_of(el, "p_model"),
        "fpops": float_of(el, "p_fpops"),
        "iops": float_of(el, "p_iops"),
        "memory_bytes": float_of(el, "m_nbytes"),
        "memory_cache_bytes": float_of(el, "m_cache"),
        "swap_bytes": float_of(el, "m_swap"),
        "disk_total_bytes": float_of(el, "d_total"),
        "disk_free_bytes": float_of(el, "d_free"),
        "os_name": text_of(el, "os_name"),
        "os_version": text_of(el, "os_version"),
        "gpus": gpus,
        "gpu_count": max(gpu_count, n_usable),
        "usable_coprocs": n_usable,
        "gpu_available": max(gpu_count, n_usable) > 0,
    }


def parse_project_status(root: ET.Element) -> List[Dict[str, Any]]:
    projects_el = root.find("projects") if root.tag != "projects" else root
    if projects_el is None:
        return []
    result: List[Dict[str, Any]] = []
    total = 0.0
    for el in projects_el.findall("project"):
        gui_urls = []
        gui_el = el.find("gui_urls")
        if gui_el is not None:
            for url_el in gui_el.findall("gui_url"):
                gui_urls.append(
                    {
                        "name": text_of(url_el, "name"),
                        "description": text_of(url_el, "description"),
                        "url": text_of(url_el, "url"),
                    }
                )
        resource_share = float_of(el, "resource_share", 100.0)
        total += resource_share
        result.append(
            {
                "master_url": text_of(el, "master_url"),
                "project_name": text_of(el, "project_name") or text_of(el, "master_url"),
                "user_name": text_of(el, "user_name"),
                "team_name": text_of(el, "team_name"),
                "host_venue": text_of(el, "host_venue"),
                "email_hash": text_of(el, "email_hash"),
                "user_total_credit": float_of(el, "user_total_credit"),
                "user_expavg_credit": float_of(el, "user_expavg_credit"),
                "host_total_credit": float_of(el, "host_total_credit"),
                "host_expavg_credit": float_of(el, "host_expavg_credit"),
                "resource_share": resource_share,
                "desired_disk_usage": float_of(el, "desired_disk_usage"),
                "nrpc_failures": int_of(el, "nrpc_failures"),
                "master_fetch_failures": int_of(el, "master_fetch_failures"),
                "min_rpc_time": float_of(el, "min_rpc_time"),
                "next_rpc_time": float_of(el, "next_rpc_time"),
                "sched_rpc_pending": int_of(el, "sched_rpc_pending"),
                "last_rpc_time": float_of(el, "last_rpc_time"),
                "njobs_success": int_of(el, "njobs_success"),
                "njobs_error": int_of(el, "njobs_error"),
                "scheduler_url": text_of(el, "scheduler_url"),
                "project_dir": text_of(el, "project_dir"),
                "gui_urls": gui_urls,
                "flags": {
                    "suspended_via_gui": flag(el, "suspended_via_gui"),
                    "dont_request_more_work": flag(el, "dont_request_more_work"),
                    "detach_when_done": flag(el, "detach_when_done"),
                    "ended": flag(el, "ended"),
                    "scheduler_rpc_in_progress": flag(el, "scheduler_rpc_in_progress"),
                    "master_url_fetch_pending": flag(el, "master_url_fetch_pending"),
                    "attached_via_acct_mgr": flag(el, "attached_via_acct_mgr"),
                    "trickle_up_pending": flag(el, "trickle_up_pending"),
                    "send_full_workload": flag(el, "send_full_workload"),
                    "no_rsc_apps": flag(el, "no_rsc_apps"),
                    "no_rsc_ams": flag(el, "no_rsc_ams"),
                    "no_rsc_pref": flag(el, "no_rsc_pref"),
                    "no_rsc_config": flag(el, "no_rsc_config"),
                },
            }
        )
    for project in result:
        project["resource_share_pct"] = (
            round((project["resource_share"] / total) * 100, 2) if total > 0 else 0.0
        )
    return result


def _parse_active_task(el: ET.Element) -> Dict[str, Any]:
    fraction = float_of(el, "fraction_done", 0.0)
    if fraction < 0:
        fraction = 0.0
    if fraction > 1:
        fraction = 1.0 if fraction <= 1.0001 else min(fraction / 100.0, 1.0)
    return {
        "active_task_state": int_of(el, "active_task_state"),
        "app_version_num": int_of(el, "app_version_num"),
        "slot": int_of(el, "slot"),
        "pid": int_of(el, "pid"),
        "scheduler_state": int_of(el, "scheduler_state"),
        "checkpoint_cpu_time": float_of(el, "checkpoint_cpu_time"),
        "fraction_done": fraction,
        "current_cpu_time": float_of(el, "current_cpu_time"),
        "elapsed_time": float_of(el, "elapsed_time"),
        "swap_size": float_of(el, "swap_size"),
        "working_set_size": float_of(el, "working_set_size"),
        "working_set_size_smoothed": float_of(el, "working_set_size_smoothed"),
        "page_fault_rate": float_of(el, "page_fault_rate"),
        "bytes_sent": float_of(el, "bytes_sent"),
        "bytes_received": float_of(el, "bytes_received"),
        "progress_rate": float_of(el, "progress_rate"),
    }


def parse_results(root: ET.Element) -> List[Dict[str, Any]]:
    results_el = root.find("results") if root.tag != "results" else root
    if results_el is None:
        return []
    tasks: List[Dict[str, Any]] = []
    for el in results_el.findall("result"):
        active_el = el.find("active_task")
        active = _parse_active_task(active_el) if active_el is not None else None
        tasks.append(
            {
                "name": text_of(el, "name"),
                "wu_name": text_of(el, "wu_name"),
                "project_url": text_of(el, "project_url"),
                "platform": text_of(el, "platform"),
                "version_num": int_of(el, "version_num"),
                "plan_class": text_of(el, "plan_class"),
                "state": int_of(el, "state"),
                "final_cpu_time": float_of(el, "final_cpu_time"),
                "final_elapsed_time": float_of(el, "final_elapsed_time"),
                "exit_status": int_of(el, "exit_status"),
                "report_deadline": float_of(el, "report_deadline"),
                "received_time": float_of(el, "received_time"),
                "estimated_cpu_time_remaining": float_of(el, "estimated_cpu_time_remaining"),
                "resources": text_of(el, "resources"),
                "project_suspended_via_gui": flag(el, "project_suspended_via_gui"),
                "report_immediately": flag(el, "report_immediately"),
                "active_task": active,
            }
        )
    return tasks


def parse_old_results(root: ET.Element) -> List[Dict[str, Any]]:
    el = root.find("old_results") if root.tag != "old_results" else root
    if el is None:
        return []
    rows: List[Dict[str, Any]] = []
    for item in el.findall("old_result"):
        rows.append(
            {
                "project_url": text_of(item, "project_url"),
                "result_name": text_of(item, "result_name"),
                "app_name": text_of(item, "app_name"),
                "exit_status": int_of(item, "exit_status"),
                "elapsed_time": float_of(item, "elapsed_time"),
                "cpu_time": float_of(item, "cpu_time"),
                "completed_time": float_of(item, "completed_time"),
                "create_time": float_of(item, "create_time"),
            }
        )
    rows.sort(key=lambda row: row["completed_time"], reverse=True)
    return rows


def parse_disk_usage(root: ET.Element) -> Dict[str, Any]:
    el = root.find("disk_usage_summary")
    if el is None:
        return {}
    projects = []
    for item in el.findall("project"):
        projects.append(
            {
                "master_url": text_of(item, "master_url"),
                "disk_usage": float_of(item, "disk_usage"),
            }
        )
    return {
        "total_bytes": float_of(el, "d_total"),
        "free_bytes": float_of(el, "d_free"),
        "boinc_bytes": float_of(el, "d_boinc"),
        "allowed_bytes": float_of(el, "d_allowed"),
        "projects": projects,
    }


def parse_messages(root: ET.Element) -> List[Dict[str, Any]]:
    el = root.find("msgs") if root.tag != "msgs" else root
    if el is None:
        return []
    messages: List[Dict[str, Any]] = []
    for item in el.findall("msg"):
        pri = int_of(item, "pri", 1)
        body = _strip(item.findtext("body"))
        if pri == 3 or body.lower().startswith("[error]"):
            level = "error"
        elif pri in (2, 4):
            level = "warning"
        else:
            level = "info"
        messages.append(
            {
                "project": text_of(item, "project"),
                "priority": pri,
                "level": level,
                "seqno": int_of(item, "seqno"),
                "body": body,
                "time": int_of(item, "time"),
            }
        )
    messages.sort(key=lambda msg: msg["seqno"])
    return messages


def parse_account_out(root: ET.Element) -> Dict[str, Any]:
    el = root.find("account_out") if root.tag != "account_out" else root
    if el is None:
        return {"error_num": 0, "error_msg": "", "authenticator": ""}
    return {
        "error_num": int_of(el, "error_num", 0),
        "error_msg": text_of(el, "error_msg"),
        "authenticator": text_of(el, "authenticator"),
    }


def parse_project_attach_reply(root: ET.Element) -> Dict[str, Any]:
    el = root.find("project_attach_reply") if root.tag != "project_attach_reply" else root
    if el is None:
        return {"error_num": 0, "messages": []}
    return {
        "error_num": int_of(el, "error_num", 0),
        "messages": [_strip(m.text) for m in el.findall("message")],
    }


def parse_project_config(root: ET.Element) -> Dict[str, Any]:
    el = root.find("project_config") if root.tag != "project_config" else root
    if el is None:
        return {"error_num": -112, "error_msg": "missing project_config"}
    platforms: List[Dict[str, str]] = []
    platforms_el = el.find("platforms")
    if platforms_el is not None:
        for item in platforms_el.findall("platform"):
            name = text_of(item, "platform_name")
            if name:
                platforms.append(
                    {
                        "platform_name": name,
                        "friendly_name": text_of(item, "user_friendly_name"),
                    }
                )
        if not platforms:
            for item in platforms_el.findall("name"):
                name = _strip(item.text)
                if name:
                    platforms.append({"platform_name": name, "friendly_name": ""})
    else:
        for item in el.findall("platform_name"):
            name = _strip(item.text)
            if name:
                platforms.append({"platform_name": name, "friendly_name": ""})
    terms_raw = text_of(el, "terms_of_use")
    terms_is_html = bool(_HTML_TAG.search(terms_raw))
    terms_plain = _strip(_HTML_TAG.sub(" ", terms_raw)) if terms_is_html else terms_raw
    terms_plain = re.sub(r"\s+", " ", terms_plain).strip()
    return {
        "error_num": int_of(el, "error_num", 0),
        "error_msg": text_of(el, "error_msg"),
        "name": text_of(el, "name"),
        "master_url": text_of(el, "master_url"),
        "web_rpc_url_base": text_of(el, "web_rpc_url_base"),
        "min_passwd_length": int_of(el, "min_passwd_length", 6),
        "account_manager": bool_value(text_of(el, "account_manager", "0")),
        "uses_username": bool_value(text_of(el, "uses_username", "0")),
        "account_creation_disabled": bool_value(text_of(el, "account_creation_disabled", "0")),
        "client_account_creation_disabled": bool_value(
            text_of(el, "client_account_creation_disabled", "0")
        ),
        "sched_stopped": bool_value(text_of(el, "sched_stopped", "0")),
        "web_stopped": bool_value(text_of(el, "web_stopped", "0")),
        "terms_of_use": terms_plain[:8000],
        "terms_is_html": terms_is_html,
        "platforms": platforms,
    }


def parse_projects_catalog(root: ET.Element) -> List[Dict[str, Any]]:
    projects_el = root.find("projects") if root.tag != "projects" else root
    if projects_el is None:
        return []
    entries: List[Dict[str, Any]] = []
    seen = set()
    for item in projects_el.findall("project"):
        url = text_of(item, "url") or text_of(item, "master_url")
        name = text_of(item, "name") or text_of(item, "project_name")
        if not url or not name:
            continue
        key = url.rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        platforms_el = item.find("platforms")
        platforms: List[str] = []
        if platforms_el is not None:
            platforms = [
                _strip(child.text)
                for child in list(platforms_el)
                if child.tag == "name" and _strip(child.text)
            ]
        description = text_of(item, "description")
        summary = text_of(item, "summary")
        if not description:
            description = summary
        if not summary:
            summary = description[:140]
        entries.append(
            {
                "name": name[:120],
                "url": url,
                "web_url": text_of(item, "web_url") or url,
                "general_area": text_of(item, "general_area") or "Other",
                "specific_area": text_of(item, "specific_area"),
                "description": description[:2000],
                "summary": summary[:300],
                "home": text_of(item, "home")[:300],
                "image": text_of(item, "image"),
                "platforms": platforms,
            }
        )
    entries.sort(key=lambda entry: entry["name"].lower())
    return entries
