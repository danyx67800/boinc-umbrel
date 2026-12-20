"""High-level panel operations: BOINC RPC orchestration, settings, telemetry."""

from __future__ import annotations

import hashlib
import logging
import platform
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from xml.etree import ElementTree as ET

from .boinc_parsers import (
    parse_account_out,
    parse_cc_status,
    parse_disk_usage,
    parse_host_info,
    parse_messages,
    parse_old_results,
    parse_project_attach_reply,
    parse_project_config,
    parse_project_status,
    parse_projects_catalog,
    parse_results,
    parse_versions,
)
from .boinc_rpc import (
    BoincAuthError,
    BoincError,
    BoincRPCClient,
    BoincRpcError,
    BoincTimeoutError,
    BoincUnavailableError,
    tagged,
)
from .config import Settings
from .errors import ApiError
from .notifications import NotificationTracker
from .prefs import (
    ERR_IN_PROGRESS,
    build_global_prefs_xml,
    normalize_prefs,
    prefs_element,
    validate_compute_settings,
)
from .resource_share import ResourceShareError, update_resource_share_file
from .security import (
    canonicalize_url,
    clean_text,
    validate_bool,
    validate_choice,
    validate_email,
    validate_float,
    validate_int,
    validate_password,
    validate_project_url,
    validate_weak_key,
)
from .state import StateStore
from .system_metrics import SystemMetrics, ThermalReader
from .updates import UpdateChecker

logger = logging.getLogger("boinc_umbrel")

EXCHANGE_VERSIONS = (
    "<exchange_versions>\n"
    "<major>8</major>\n"
    "<minor>0</minor>\n"
    "<release>0</release>\n"
    "<name>BOINC Umbrel</name>\n"
    "</exchange_versions>"
)

PROJECT_ACTIONS = {
    "detach": "project_detach",
    "reset": "project_reset",
    "update": "project_update",
    "suspend": "project_suspend",
    "resume": "project_resume",
    "nomorework": "project_nomorework",
    "allowmorework": "project_allowmorework",
    "detach_when_done": "project_detach_when_done",
    "dont_detach_when_done": "project_dont_detach_when_done",
}

TASK_ACTIONS = {
    "suspend": "suspend_result",
    "resume": "resume_result",
    "abort": "abort_result",
}

RUN_MODES = {"auto", "always", "never", "restore"}

ERROR_CODE_MAP = {
    -112: "project_bad_reply",
    -136: "account_not_found",
    -155: "invalid_credentials",
    -161: "account_not_found",
    -183: "project_down",
    -184: "project_unreachable",
    -188: "invalid_username",
    -189: "invalid_project_url",
    -203: "network_unavailable",
    -205: "invalid_email",
    -206: "invalid_credentials",
    -207: "email_in_use",
    -208: "registration_disabled",
    -219: "invalid_project_url",
    -224: "project_unreachable",
    -242: "terms_required",
}

DEFAULT_COMPUTE_SETTINGS: Dict[str, Any] = {
    "cpu_usage_limit": 100.0,
    "ram_max_pct": 50.0,
    "disk_max_used_pct": 90.0,
    "disk_max_used_gb": 0.0,
    "disk_min_free_gb": 0.1,
    "compute_mode": "always",
    "schedule_enabled": False,
    "start_hour": 0.0,
    "end_hour": 0.0,
    "net_schedule_enabled": False,
    "net_start_hour": 0.0,
    "net_end_hour": 0.0,
    "max_upload_kbps": 0.0,
    "max_download_kbps": 0.0,
    "daily_xfer_limit_mb": 0.0,
    "daily_xfer_period_days": 0,
    "gpu_enabled": False,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _classify_task(task: Dict[str, Any], project: Optional[Dict[str, Any]]) -> str:
    active = task.get("active_task")
    state = int(task.get("state", 0))
    if active:
        if int(active.get("active_task_state", 0)) == 1:
            return "running"
        return "suspended"
    if state == 0:
        return "queued"
    if state == 1:
        return "downloading"
    if state == 2:
        return "queued"
    if state == 3:
        return "error"
    if state == 4:
        return "uploading"
    if state == 5:
        return "completed"
    if state == 6:
        return "aborted"
    if state == 7:
        return "error"
    return "queued"


def _platform_flags(platforms: List[str]) -> Dict[str, bool]:
    lowered = [p.lower() for p in platforms]
    linux_x64 = any(
        ("x86_64" in p or "x86-64" in p or "amd64" in p) and "linux" in p for p in lowered
    )
    linux_arm64 = any(
        ("aarch64" in p or "arm64" in p) and "linux" in p and "android" not in p
        for p in lowered
    )
    linux_arm = any(
        ("arm" in p and "linux" in p and "aarch64" not in p and "arm64" not in p and "android" not in p)
        for p in lowered
    )
    windows = any(p.startswith("windows") or "win32" in p or "win64" in p for p in lowered)
    macos = any("apple-darwin" in p or "macos" in p or "mac_os" in p for p in lowered)
    android = any("android" in p for p in lowered)
    gpu = any(
        token in p
        for p in lowered
        for token in ("nvidia", "cuda", "amd", "ati", "intel_gpu", "opencl", "gpu")
    )
    return {
        "linux_x64": linux_x64,
        "linux_arm64": linux_arm64,
        "linux_arm": linux_arm,
        "windows": windows,
        "macos": macos,
        "android": android,
        "gpu": gpu,
    }


def _default_automation(state: Dict[str, Any]) -> Dict[str, Any]:
    auto = dict(state.get("automation") or {})
    return {
        "idle_only": bool(auto.get("idle_only", False)),
        "idle_cpu_threshold_pct": int(auto.get("idle_cpu_threshold_pct", 25)),
        "idle_wait_seconds": int(auto.get("idle_wait_seconds", 60)),
        "temp_limit_c": float(auto.get("temp_limit_c", 0) or 0),
        "gpu_enabled": bool(auto.get("gpu_enabled", False)),
    }


class PanelService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.rpc = BoincRPCClient(
            settings.boinc_host,
            settings.boinc_port,
            settings.rpc_password,
            timeout=settings.rpc_timeout,
        )
        self.store = StateStore(settings.state_file)
        self.metrics = SystemMetrics(settings.proc_root)
        self.thermal = ThermalReader(settings.thermal_root)
        self.notifications = NotificationTracker(self.store)
        self.updates = UpdateChecker(
            settings.github_repo,
            settings.version,
            api_base=settings.github_api_base,
            token=settings.github_token,
            cache_ttl=settings.update_cache_ttl,
        )
        self._catalog_lock = threading.Lock()
        self._catalog_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._automation_lock = threading.RLock()
        self._rpc_lock = threading.RLock()
        self._live_metrics: Optional[Dict[str, Any]] = None
        self._latest_temp: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ RPC basics

    @staticmethod
    def _run_mode_body(mode: str) -> str:
        return (
            "<set_run_mode>\n"
            f"<{mode}/>\n"
            "  <duration>0.000000</duration>\n"
            "</set_run_mode>"
        )

    @staticmethod
    def _gpu_mode_body(mode: str) -> str:
        return (
            "<set_gpu_mode>\n"
            f"<{mode}/>\n"
            "  <duration>0.000000</duration>\n"
            "</set_gpu_mode>"
        )

    def _rpc_error(self, exc: BoincError) -> ApiError:
        if isinstance(exc, (BoincUnavailableError, BoincTimeoutError)):
            return ApiError(exc.status_code, exc.code, exc.message)
        if isinstance(exc, BoincAuthError):
            return ApiError(exc.status_code, exc.code, exc.message)
        return ApiError(502, exc.code, exc.message)

    def _require_ready(self) -> None:
        if not self.rpc.ping():
            exc = BoincUnavailableError("Cannot connect to the BOINC client")
            raise self._rpc_error(exc)

    # ------------------------------------------------------------------ snapshots

    def _snapshot(self) -> Dict[str, Any]:
        calls = [
            ("versions", EXCHANGE_VERSIONS),
            ("cc_status", "<get_cc_status/>"),
            ("host_info", "<get_host_info/>"),
            ("projects", "<get_project_status/>"),
            ("results", "<get_results>\n<active_only>0</active_only>\n</get_results>"),
            ("old_results", "<get_old_results/>"),
            ("disk_usage", "<get_disk_usage/>"),
        ]
        replies = self.rpc.batch(calls)
        versions = parse_versions(replies["versions"])
        cc_status = parse_cc_status(replies["cc_status"])
        host = parse_host_info(replies["host_info"])
        projects = parse_project_status(replies["projects"])
        tasks = parse_results(replies["results"])
        old_results = parse_old_results(replies["old_results"])
        disk_usage = parse_disk_usage(replies["disk_usage"])

        projects_by_url: Dict[str, Dict[str, Any]] = {}
        for project in projects:
            url = canonicalize_url(project["master_url"])
            project["master_url"] = url
            if not project["project_name"]:
                project["project_name"] = url
            projects_by_url[url] = project

        for task in tasks:
            url = canonicalize_url(task["project_url"])
            task["project_url"] = url
            project = projects_by_url.get(url)
            task["project_name"] = (
                project["project_name"] if project else (url or "BOINC")
            )
            task["category"] = _classify_task(task, project)
            task["project_suspended_via_gui"] = bool(
                task.get("project_suspended_via_gui")
                or (project and project["flags"].get("suspended_via_gui"))
            )

        for row in old_results:
            url = canonicalize_url(row.get("project_url", ""))
            row["project_url"] = url
            project = projects_by_url.get(url)
            row["project_name"] = project["project_name"] if project else (url or "BOINC")
            row["category"] = "error" if int(row.get("exit_status", 0)) != 0 else "completed"

        totals = {
            "user_total_credit": sum(float(p["user_total_credit"]) for p in projects),
            "host_total_credit": sum(float(p["host_total_credit"]) for p in projects),
            "user_expavg_credit": sum(float(p["user_expavg_credit"]) for p in projects),
            "host_expavg_credit": sum(float(p["host_expavg_credit"]) for p in projects),
            "resource_share_total": sum(float(p["resource_share"]) for p in projects),
        }
        return {
            "client": versions,
            "cc_status": cc_status,
            "host": host,
            "projects": projects,
            "tasks": tasks,
            "old_results": old_results,
            "disk_usage": disk_usage,
            "totals": totals,
        }

    def _metrics_payload(self) -> Dict[str, Any]:
        state = self.store.snapshot()
        history = list(state.get("history") or [])
        if history:
            current = dict(history[-1])
        elif self._live_metrics is not None:
            current = dict(self._live_metrics)
        else:
            current = {
                "t": int(time.time()),
                "cpu_pct": None,
                "ram_pct": None,
                "ram_used_bytes": 0,
                "ram_total_bytes": 0,
                "temp_c": None,
            }
        return {"current": current, "history": history[-self.settings.history_limit :]}

    def _temperature(self) -> Dict[str, Any]:
        if self._latest_temp is None:
            self._latest_temp = self.thermal.read()
        return dict(self._latest_temp)

    def automation_status(self) -> Dict[str, Any]:
        state = self.store.snapshot()
        auto = _default_automation(state)
        return {
            **auto,
            "holds": sorted(state.get("holds") or []),
            "managed_pause": bool(state.get("managed_pause", False)),
            "manual_pause": bool(state.get("manual_pause", False)),
            "temperature": self._temperature(),
            "sample_interval": self.settings.sample_interval,
        }

    def dashboard(self) -> Dict[str, Any]:
        try:
            snapshot = self._snapshot()
        except (BoincUnavailableError, BoincTimeoutError, BoincAuthError) as exc:
            logger.info("BOINC dashboard unavailable: %s", exc.code)
            return {
                "connected": False,
                "error": {"code": exc.code, "message": exc.message},
                "updated_at": int(time.time()),
                "client": None,
                "host": None,
                "projects": [],
                "tasks": [],
                "old_results": [],
                "disk_usage": {},
                "totals": {
                    "user_total_credit": 0.0,
                    "host_total_credit": 0.0,
                    "user_expavg_credit": 0.0,
                    "host_expavg_credit": 0.0,
                    "resource_share_total": 0.0,
                },
                "metrics": self._metrics_payload(),
                "automation": self.automation_status(),
            }
        except BoincRpcError as exc:
            raise self._rpc_error(exc) from exc

        self.notifications.process(snapshot)
        payload = dict(snapshot)
        payload.update(
            {
                "connected": True,
                "error": None,
                "updated_at": int(time.time()),
                "old_results": snapshot["old_results"][:80],
                "metrics": self._metrics_payload(),
                "automation": self.automation_status(),
            }
        )
        return payload

    # ------------------------------------------------------------------ background automation

    def _evaluate_holds(
        self,
        history: List[Dict[str, Any]],
        temp: Dict[str, Any],
        state: Dict[str, Any],
        now: int,
    ) -> Set[str]:
        previous = set(state.get("holds") or [])
        auto = _default_automation(state)
        holds: Set[str] = set()

        limit = float(auto["temp_limit_c"] or 0)
        if limit > 0 and temp.get("available") and temp.get("max_c") is not None:
            temp_c = float(temp["max_c"])
            if temp_c >= limit:
                holds.add("thermal")
            elif "thermal" in previous and temp_c > limit - 3.0:
                holds.add("thermal")

        if auto["idle_only"]:
            threshold = float(auto["idle_cpu_threshold_pct"])
            wait = float(auto["idle_wait_seconds"])
            samples = [
                float(item["cpu_pct"])
                for item in history
                if item.get("cpu_pct") is not None and float(item.get("t", 0)) >= now - wait - 0.5
            ]
            if (
                len(history) >= 2
                and len(samples) >= 2
                and (now - float(history[0].get("t", now))) >= wait * 0.8 - 1.0
            ):
                average = sum(samples) / len(samples)
                if average > threshold:
                    holds.add("idle")
                elif "idle" in previous and average > threshold - 5.0:
                    holds.add("idle")
        return holds

    def _apply_hold_transition(
        self,
        holds: Set[str],
        state: Dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> Tuple[bool, Optional[str]]:
        """Pause/resume BOINC based on active holds. Returns (managed_pause, error)."""
        managed = bool(state.get("managed_pause", False))
        manual = bool(state.get("manual_pause", False))
        if manual:
            return managed, None
        if holds and not managed:
            if dry_run:
                return True, None
            try:
                self.rpc.batch([("mode", self._run_mode_body("never"))])
                return True, None
            except BoincError as exc:
                return managed, exc.code
        if not holds and managed:
            if dry_run:
                return False, None
            try:
                self.rpc.batch([("mode", self._run_mode_body("auto"))])
                return False, None
            except BoincError as exc:
                return managed, exc.code
        return managed, None

    def tick(self) -> None:
        now = int(time.time())
        sample = self.metrics.sample()
        temp = self.thermal.read()
        self._latest_temp = temp
        entry = {
            "t": now,
            "cpu_pct": sample["cpu_pct"],
            "ram_pct": sample["ram_pct"],
            "ram_used_bytes": sample["ram_used_bytes"],
            "ram_total_bytes": sample["ram_total_bytes"],
            "temp_c": temp.get("max_c"),
        }
        self._live_metrics = entry
        with self._automation_lock:
            state = self.store.snapshot()
            history = list(state.get("history") or [])
            if sample["cpu_pct"] is not None:
                if history and history[-1].get("t") == now:
                    history[-1] = entry
                else:
                    history.append(entry)
                history = history[-self.settings.history_limit :]
            holds = self._evaluate_holds(history, temp, state, now)
            managed, _error = self._apply_hold_transition(holds, state)

            def apply(data: Dict[str, Any]) -> None:
                data["history"] = history
                data["holds"] = sorted(holds)
                data["managed_pause"] = managed

            self.store.mutate(apply)
        try:
            snapshot = self._snapshot()
            self.notifications.process(snapshot)
        except BoincError:
            pass

    # ------------------------------------------------------------------ run mode

    def set_run_mode(self, mode: str) -> Dict[str, Any]:
        mode = validate_choice(mode, "mode", {"auto", "never"})
        with self._automation_lock:
            try:
                self.rpc.batch([("mode", self._run_mode_body(mode))])
            except BoincError as exc:
                raise self._rpc_error(exc) from exc

            def apply(data: Dict[str, Any]) -> None:
                data["holds"] = []
                data["managed_pause"] = False
                data["manual_pause"] = mode == "never"

            self.store.mutate(apply)
        return {"ok": True, "mode": mode}

    # ------------------------------------------------------------------ project catalog

    def _load_fallback_catalog(self) -> Tuple[List[Dict[str, Any]], str]:
        path = self.settings.fallback_projects
        try:
            root = ET.fromstring(path.read_text(encoding="utf-8", errors="replace"))
            entries = parse_projects_catalog(root)
            return entries, "bundled"
        except (OSError, ET.ParseError):
            logger.warning("Bundled project list is missing or invalid: %s", path)
            return [], "bundled"

    def project_catalog(self) -> Dict[str, Any]:
        now = time.time()
        with self._catalog_lock:
            if self._catalog_cache is not None and now - self._catalog_cache[0] < 3600:
                return dict(self._catalog_cache[1])
        entries: List[Dict[str, Any]] = []
        source = "boinc-client"
        try:
            replies = self.rpc.batch([("projects", "<get_all_projects_list/>")])
            entries = parse_projects_catalog(replies["projects"])
        except BoincError:
            entries = []
        if not entries:
            entries, source = self._load_fallback_catalog()

        machine = platform.machine().lower()
        if machine in ("aarch64", "arm64"):
            host_arch = "arm64"
        elif machine in ("x86_64", "amd64"):
            host_arch = "x64"
        else:
            host_arch = "other"

        result_entries: List[Dict[str, Any]] = []
        seen = set()
        for entry in entries:
            url = canonicalize_url(entry["url"])
            if not url or url in seen:
                continue
            seen.add(url)
            flags = _platform_flags(entry.get("platforms") or [])
            host_compatible = (
                flags["linux_arm64"] if host_arch == "arm64" else flags["linux_x64"] if host_arch == "x64" else False
            )
            labels: List[str] = []
            if flags["linux_x64"]:
                labels.append("Linux x64")
            if flags["linux_arm64"]:
                labels.append("Linux ARM64")
            if flags["linux_arm"]:
                labels.append("Linux ARM")
            if flags["windows"]:
                labels.append("Windows")
            if flags["macos"]:
                labels.append("macOS")
            if flags["android"]:
                labels.append("Android")
            if flags["gpu"]:
                labels.append("GPU")
            if not labels:
                labels.append("Piattaforme varie")
            category_id = (entry.get("general_area") or "").lower()
            if "biology" in category_id or "medicine" in category_id:
                category = "biology"
            elif "physical" in category_id or "astronomy" in category_id or "physics" in category_id or "chem" in category_id:
                category = "physics"
            elif "math" in category_id or "comput" in category_id or "game" in category_id:
                category = "math"
            elif "earth" in category_id or "climate" in category_id:
                category = "earth"
            else:
                category = "multiple"
            result_entries.append(
                {
                    "name": entry["name"],
                    "url": url,
                    "web_url": entry.get("web_url") or url,
                    "general_area": entry.get("general_area") or "Other",
                    "specific_area": entry.get("specific_area") or "",
                    "description": entry.get("description") or "",
                    "summary": entry.get("summary") or "",
                    "home": entry.get("home") or "",
                    "category": category,
                    "platforms": entry.get("platforms") or [],
                    "platform_labels": labels,
                    "flags": flags,
                    "host_compatible": bool(host_compatible),
                }
            )
        result_entries.sort(key=lambda item: item["name"].lower())
        payload = {
            "projects": result_entries,
            "source": source,
            "host_arch": host_arch,
            "fetched_at": int(now),
        }
        with self._catalog_lock:
            self._catalog_cache = (now, payload)
        return dict(payload)

    def _catalog_name(self, project_url: str) -> str:
        try:
            catalog = self.project_catalog()
            for entry in catalog["projects"]:
                if entry["url"] == project_url:
                    return entry["name"]
        except Exception:  # pragma: no cover - catalog must never block attach
            pass
        return project_url

    # ------------------------------------------------------------------ project config & attach

    @staticmethod
    def _md5_hex(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _poll_deadline(total: float) -> float:
        return time.monotonic() + max(5.0, total)

    def _poll_project_config(self, conn: Any, deadline: float) -> Dict[str, Any]:
        while True:
            root = conn.call("<get_project_config_poll/>")
            config = parse_project_config(root)
            if config["error_num"] == ERR_IN_PROGRESS:
                if time.monotonic() > deadline:
                    raise BoincTimeoutError("Timed out while fetching project configuration")
                time.sleep(self.settings.poll_interval)
                continue
            return config

    def _fetch_project_config_on(self, conn: Any, project_url: str) -> Dict[str, Any]:
        conn.call(EXCHANGE_VERSIONS)
        body = f"<get_project_config>\n{tagged('url', project_url)}\n</get_project_config>"
        try:
            conn.call(body)
        except BoincRpcError as exc:
            raise ApiError(502, "project_config_failed", exc.message) from exc
        config = self._poll_project_config(conn, self._poll_deadline(min(self.settings.attach_timeout, 30.0)))
        return config

    def get_project_config(self, raw_url: Any) -> Dict[str, Any]:
        url = validate_project_url(raw_url)
        try:
            with self.rpc.session() as conn:
                config = self._fetch_project_config_on(conn, url)
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        if config["error_num"] != 0:
            raise self._project_error(config["error_num"], config.get("error_msg", ""), "config")
        return {
            "project_url": url,
            "name": config["name"] or self._catalog_name(url),
            "master_url": canonicalize_url(config["master_url"] or url),
            "min_passwd_length": max(1, int(config["min_passwd_length"] or 6)),
            "uses_username": bool(config["uses_username"]),
            "account_creation_disabled": bool(config["account_creation_disabled"]),
            "client_account_creation_disabled": bool(config["client_account_creation_disabled"]),
            "sched_stopped": bool(config["sched_stopped"]),
            "web_stopped": bool(config["web_stopped"]),
            "terms_of_use": config["terms_of_use"],
            "terms_is_html": config["terms_is_html"],
            "platforms": config["platforms"][:40],
        }

    @staticmethod
    def _project_error(error_num: int, error_msg: str, stage: str) -> ApiError:
        code = ERROR_CODE_MAP.get(int(error_num))
        message_lower = (error_msg or "").lower()
        if code is None:
            if "already attached" in message_lower:
                code = "already_attached"
            elif "password" in message_lower and ("invalid" in message_lower or "incorrect" in message_lower or "bad" in message_lower):
                code = "invalid_credentials"
            elif "email" in message_lower and ("invalid" in message_lower or "not found" in message_lower or "no account" in message_lower):
                code = "invalid_email"
            elif "account" in message_lower and ("not found" in message_lower or "no such" in message_lower):
                code = "account_not_found"
            elif "disabled" in message_lower and ("creation" in message_lower or "register" in message_lower):
                code = "registration_disabled"
            elif "user name" in message_lower or "username" in message_lower:
                code = "invalid_username"
            else:
                code = "project_error"
        status = 409 if code == "already_attached" else 400
        fields = {"rpc_error_num": str(int(error_num))}
        if error_msg:
            fields["project_message"] = error_msg[:300]
        return ApiError(status, code, error_msg or code, fields=fields)

    def _poll_account(self, conn: Any, kind: str, deadline: float) -> Dict[str, Any]:
        while True:
            root = conn.call(f"<{kind}_poll/>")
            result = parse_account_out(root)
            if result["error_num"] == ERR_IN_PROGRESS:
                if time.monotonic() > deadline:
                    raise BoincTimeoutError("The BOINC project did not reply in time")
                time.sleep(self.settings.poll_interval)
                continue
            return result

    def _attach_with_authenticator(
        self,
        conn: Any,
        project_url: str,
        project_name: str,
        authenticator: str,
        deadline: float,
    ) -> None:
        body = (
            "<project_attach>\n"
            f"{tagged('project_url', project_url)}\n"
            f"{tagged('authenticator', authenticator)}\n"
            f"{tagged('project_name', project_name)}\n"
            "</project_attach>"
        )
        try:
            conn.call(body)
        except BoincRpcError as exc:
            if "already attached" in exc.message.lower():
                raise ApiError(409, "already_attached", exc.message) from exc
            raise self._project_error(exc.rpc_code or 0, exc.message, "attach") from exc
        while True:
            root = conn.call("<project_attach_poll/>")
            reply = parse_project_attach_reply(root)
            if reply["error_num"] == ERR_IN_PROGRESS:
                if time.monotonic() > deadline:
                    raise BoincTimeoutError("The BOINC client did not finish the attach request")
                time.sleep(self.settings.poll_interval)
                continue
            if reply["error_num"] != 0:
                message = " ".join(reply["messages"]) or ""
                raise self._project_error(reply["error_num"], message, "attach")
            return

    def attach_project(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "validation_error", "Request body must be an object")
        mode = validate_choice(payload.get("mode"), "mode", {"weak_key", "login", "register"})
        project_url = validate_project_url(payload.get("project_url"))
        project_name = clean_text(
            payload.get("project_name") or "",
            "project_name",
            min_len=1,
            max_len=120,
            required=False,
        ) or self._catalog_name(project_url)

        deadline = self._poll_deadline(self.settings.attach_timeout)
        try:
            with self.rpc.session() as conn:
                if mode == "weak_key":
                    authenticator = validate_weak_key(payload.get("weak_key"))
                    self._attach_with_authenticator(conn, project_url, project_name, authenticator, deadline)
                    verified = False
                elif mode == "login":
                    email = validate_email(payload.get("email"))
                    password = validate_password(payload.get("password"))
                    passwd_hash = self._md5_hex(password + email)
                    lookup = (
                        "<lookup_account>\n"
                        f"{tagged('url', project_url)}\n"
                        f"{tagged('email_addr', email)}\n"
                        f"{tagged('passwd_hash', passwd_hash)}\n"
                        "<ldap_auth>0</ldap_auth>\n"
                        "</lookup_account>"
                    )
                    conn.call(EXCHANGE_VERSIONS)
                    conn.call(lookup)
                    result = self._poll_account(conn, "lookup_account", deadline)
                    if result["error_num"] != 0 or not result["authenticator"]:
                        raise self._project_error(result["error_num"], result["error_msg"], "lookup")
                    self._attach_with_authenticator(
                        conn, project_url, project_name, result["authenticator"], deadline
                    )
                    verified = True
                else:
                    email = validate_email(payload.get("email"))
                    password = validate_password(payload.get("password"))
                    user_name = clean_text(payload.get("user_name"), "user_name", min_len=1, max_len=100)
                    consent = validate_bool(payload.get("consented_to_terms", False), "consented_to_terms")
                    conn.call(EXCHANGE_VERSIONS)
                    config = self._fetch_project_config_on(conn, project_url)
                    if config["error_num"] == 0:
                        if config["client_account_creation_disabled"] or config["account_creation_disabled"]:
                            raise ApiError(409, "registration_disabled")
                        min_length = max(1, int(config["min_passwd_length"] or 6))
                        if len(password) < min_length:
                            raise ApiError(
                                422,
                                "password_too_short",
                                fields={"password": str(min_length)},
                            )
                        if config["uses_username"] and not user_name:
                            raise ApiError(422, "validation_error", fields={"user_name": "required"})
                    passwd_hash = self._md5_hex(password + email)
                    body = (
                        "<create_account>\n"
                        f"{tagged('url', project_url)}\n"
                        f"{tagged('email_addr', email)}\n"
                        f"{tagged('passwd_hash', passwd_hash)}\n"
                        f"{tagged('user_name', user_name)}\n"
                        "<team_name></team_name>\n"
                        + ("<consented_to_terms/>\n" if consent else "")
                        + "</create_account>"
                    )
                    try:
                        conn.call(body)
                    except BoincRpcError as exc:
                        raise self._project_error(exc.rpc_code or 0, exc.message, "register") from exc
                    result = self._poll_account(conn, "create_account", deadline)
                    if result["error_num"] != 0 or not result["authenticator"]:
                        raise self._project_error(result["error_num"], result["error_msg"], "register")
                    self._attach_with_authenticator(
                        conn, project_url, project_name, result["authenticator"], deadline
                    )
                    verified = True
        except BoincError as exc:
            raise self._rpc_error(exc) from exc

        return {
            "ok": True,
            "mode": mode,
            "project_url": project_url,
            "project_name": project_name,
            "verified": verified,
            "authenticator_received": mode != "weak_key",
        }

    # ------------------------------------------------------------------ projects actions

    def _require_attached(self, project_url: str) -> str:
        url = validate_project_url(project_url)
        try:
            replies = self.rpc.batch([("projects", "<get_project_status/>")])
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        projects = parse_project_status(replies["projects"])
        if not any(canonicalize_url(p["master_url"]) == url for p in projects):
            raise ApiError(404, "project_not_found")
        return url

    def project_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "validation_error", "Request body must be an object")
        action = validate_choice(payload.get("action"), "action", set(PROJECT_ACTIONS))
        url = self._require_attached(payload.get("project_url"))
        tag = PROJECT_ACTIONS[action]
        try:
            self.rpc.batch([("result", f"<{tag}>\n{tagged('project_url', url)}\n</{tag}>")])
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        return {"ok": True, "action": action, "project_url": url}

    def set_resource_share(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "validation_error", "Request body must be an object")
        share = validate_int(payload.get("resource_share"), "resource_share", minimum=1, maximum=10000)
        url = self._require_attached(payload.get("project_url"))
        with self._rpc_lock:
            try:
                replies = self.rpc.batch([("projects", "<get_project_status/>")])
                projects = parse_project_status(replies["projects"])
                project = next(
                    (p for p in projects if canonicalize_url(p["master_url"]) == url), None
                )
                if project is None:
                    raise ApiError(404, "project_not_found")
                if project["flags"].get("scheduler_rpc_in_progress"):
                    raise ApiError(409, "project_busy")
            except BoincError as exc:
                raise self._rpc_error(exc) from exc
            try:
                update_resource_share_file(self.settings.boinc_data_dir, url, share)
            except ResourceShareError as exc:
                status = 404 if exc.code == "account_file_not_found" else 500
                raise ApiError(status, exc.code, exc.message) from exc
            # BOINC has no RPC setter for resource share. Ask the client to exit;
            # Docker restarts the container and BOINC reloads account_*.xml.
            try:
                with self.rpc.session() as conn:
                    try:
                        conn.call("<quit/>")
                    except BoincUnavailableError:
                        pass
            except BoincUnavailableError:
                pass
            if not self._wait_for_client(timeout=40.0):
                raise ApiError(504, "client_restart_timeout")
            try:
                replies = self.rpc.batch([("projects", "<get_project_status/>")])
            except BoincError as exc:
                raise self._rpc_error(exc) from exc
            projects = parse_project_status(replies["projects"])
            updated = next(
                (p for p in projects if canonicalize_url(p["master_url"]) == url), None
            )
            if updated is None:
                raise ApiError(500, "share_not_applied")
            updated["master_url"] = canonicalize_url(updated["master_url"])
            return {"ok": True, "project": updated}

    # ------------------------------------------------------------------ tasks

    def task_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "validation_error", "Request body must be an object")
        action = validate_choice(payload.get("action"), "action", set(TASK_ACTIONS))
        project_url = validate_project_url(payload.get("project_url"))
        name = clean_text(payload.get("name"), "name", min_len=1, max_len=255)
        tag = TASK_ACTIONS[action]
        body = (
            f"<{tag}>\n"
            f"{tagged('project_url', project_url)}\n"
            f"{tagged('name', name)}\n"
            f"</{tag}>"
        )
        try:
            self.rpc.batch([("result", body)])
        except BoincRpcError as exc:
            raise ApiError(400, "task_action_failed", exc.message, fields={"rpc_error": exc.message[:200]}) from exc
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        return {"ok": True, "action": action, "name": name}

    # ------------------------------------------------------------------ logs

    def logs(
        self,
        *,
        level: str = "all",
        project: str = "",
        query: str = "",
        limit: int = 500,
        after_seqno: int = 0,
    ) -> Dict[str, Any]:
        level = validate_choice(level, "level", {"all", "info", "warning", "error"})
        limit = validate_int(limit, "limit", minimum=1, maximum=2000)
        after_seqno = validate_int(after_seqno, "after_seqno", minimum=0, maximum=2**31 - 1)
        if project:
            project = canonicalize_url(clean_text(project, "project", max_len=500))
        query = clean_text(query, "q", max_len=200, required=False)
        try:
            replies = self.rpc.batch(
                [("messages", f"<get_messages>\n<seqno>{after_seqno}</seqno>\n</get_messages>")]
            )
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        messages = parse_messages(replies["messages"])
        max_seqno = max((m["seqno"] for m in messages), default=after_seqno)
        filtered: List[Dict[str, Any]] = []
        query_lower = query.lower()
        for message in messages:
            if level != "all" and message["level"] != level:
                continue
            if project:
                msg_project = canonicalize_url(message.get("project", "")) if message.get("project") else ""
                if msg_project != project:
                    continue
            if query_lower and query_lower not in message["body"].lower():
                continue
            filtered.append(message)
        total = len(filtered)
        return {
            "messages": filtered[-limit:],
            "total": total,
            "max_seqno": max_seqno,
            "project": project,
        }

    # ------------------------------------------------------------------ settings

    def _validate_automation_fields(
        self, payload: Dict[str, Any], current: Dict[str, Any]
    ) -> Dict[str, Any]:
        result = dict(current)
        if "idle_cpu_threshold_pct" in payload:
            result["idle_cpu_threshold_pct"] = validate_int(
                payload["idle_cpu_threshold_pct"], "idle_cpu_threshold_pct", minimum=5, maximum=95
            )
        if "idle_wait_seconds" in payload:
            result["idle_wait_seconds"] = validate_int(
                payload["idle_wait_seconds"], "idle_wait_seconds", minimum=10, maximum=3600
            )
        if "temp_limit_c" in payload:
            value = validate_float(payload["temp_limit_c"], "temp_limit_c", minimum=0.0, maximum=120.0)
            if 0 < value < 30:
                raise ApiError(
                    422,
                    "validation_error",
                    "Temperature limit must be 0 (off) or at least 30 C",
                    fields={"temp_limit_c": "out_of_range"},
                )
            result["temp_limit_c"] = value
        return result

    def _working_prefs(self) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        replies = self.rpc.batch(
            [
                ("host_info", "<get_host_info/>"),
                ("prefs", "<get_global_prefs_working/>"),
            ]
        )
        host = parse_host_info(replies["host_info"])
        prefs = normalize_prefs(prefs_element(replies["prefs"]), host["ncpus"])
        return host, prefs

    def _remember_compute(self, prefs: Dict[str, Any], ncpus: int) -> None:
        stored = dict(DEFAULT_COMPUTE_SETTINGS)
        stored.update({key: prefs[key] for key in DEFAULT_COMPUTE_SETTINGS if key in prefs})
        stored["max_cpu_cores"] = prefs["max_cpu_cores"]
        stored["ncpus"] = ncpus

        def apply(data: Dict[str, Any]) -> None:
            data["last_compute_settings"] = stored
            auto = data.setdefault("automation", {})
            auto["idle_only"] = prefs["compute_mode"] == "idle_only"
            auto["gpu_enabled"] = bool(prefs["gpu_enabled"])

        self.store.mutate(apply)

    def get_settings(self) -> Dict[str, Any]:
        try:
            host, prefs = self._working_prefs()
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        if prefs["gpu_enabled"] and not host["gpu_available"]:
            prefs["gpu_enabled"] = False
        self._remember_compute(prefs, host["ncpus"])
        state = self.store.snapshot()
        auto = _default_automation(state)
        auto["temperature"] = self._temperature()
        auto["holds"] = sorted(state.get("holds") or [])
        auto["managed_pause"] = bool(state.get("managed_pause", False))
        auto["manual_pause"] = bool(state.get("manual_pause", False))
        return {
            "prefs": prefs,
            "automation": auto,
            "ui": state.get("ui", {}),
            "notification_prefs": state.get("notification_prefs", {}),
            "gpu_available": bool(host["gpu_available"]),
            "gpus": host.get("gpus", []),
            "ncpus": host["ncpus"],
            "memory_total_bytes": host.get("memory_bytes", 0),
        }

    def set_compute_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "validation_error", "Request body must be an object")
        with self._automation_lock:
            try:
                host, _current_prefs = self._working_prefs()
            except BoincError as exc:
                raise self._rpc_error(exc) from exc
            ncpus = host["ncpus"]
            clean = validate_compute_settings(payload, ncpus)
            if clean["gpu_enabled"] and not host["gpu_available"]:
                raise ApiError(409, "gpu_unavailable")
            state = self.store.snapshot()
            auto = _default_automation(state)
            auto = self._validate_automation_fields(payload, auto)
            auto["idle_only"] = clean["compute_mode"] == "idle_only"
            auto["gpu_enabled"] = clean["gpu_enabled"]

            prefs_xml = build_global_prefs_xml(clean, ncpus)
            gpu_mode = "auto" if clean["gpu_enabled"] else "never"
            try:
                self.rpc.batch(
                    [
                        (
                            "set_prefs",
                            f"<set_global_prefs_override>\n{prefs_xml}\n</set_global_prefs_override>",
                        ),
                        ("read_prefs", "<read_global_prefs_override/>"),
                        ("gpu", self._gpu_mode_body(gpu_mode)),
                    ]
                )
            except BoincError as exc:
                raise self._rpc_error(exc) from exc

            now = int(time.time())
            temp = self._temperature()
            history = list(state.get("history") or [])
            new_state_hint = {
                "automation": auto,
                "holds": state.get("holds") or [],
            }
            holds = self._evaluate_holds(history, temp, new_state_hint, now)
            managed, error_code = self._apply_hold_transition(holds, state)
            stored = {"ncpus": ncpus, **clean}

            def apply(data: Dict[str, Any]) -> None:
                data["automation"] = auto
                data["holds"] = sorted(holds)
                data["managed_pause"] = managed
                data["last_compute_settings"] = stored

            self.store.mutate(apply)
            if error_code:
                logger.warning("Saved preferences but automation mode update failed: %s", error_code)
        return self.get_settings()

    def set_ui_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict) or not payload:
            raise ApiError(422, "validation_error", "No UI settings provided")
        updates: Dict[str, Any] = {}
        if "theme" in payload:
            updates["theme"] = validate_choice(payload["theme"], "theme", {"dark", "light"})
        if "language" in payload:
            updates["language"] = validate_choice(payload["language"], "language", {"it", "en"})
        if "onboarding_dismissed" in payload:
            updates["onboarding_dismissed"] = validate_bool(
                payload["onboarding_dismissed"], "onboarding_dismissed"
            )
        state = self.store.set_section("ui", updates)
        return {"ui": state.get("ui", {})}

    def set_notification_prefs(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict) or not payload:
            raise ApiError(422, "validation_error", "No notification settings provided")
        allowed = {"task_completed", "task_error", "project_stuck"}
        updates: Dict[str, bool] = {}
        for key, value in payload.items():
            if key not in allowed:
                raise ApiError(422, "validation_error", f"Unknown notification setting: {key}")
            updates[key] = validate_bool(value, key)
        state = self.store.set_section("notification_prefs", updates)
        return {"notification_prefs": state.get("notification_prefs", {})}

    def recent_notifications(self, limit: int = 30) -> Dict[str, Any]:
        limit = validate_int(limit, "limit", minimum=1, maximum=100)
        state = self.store.snapshot()
        return {
            "events": self.notifications.recent(limit),
            "prefs": state.get("notification_prefs", {}),
        }

    def check_updates(self, force: bool = False) -> Dict[str, Any]:
        return self.updates.check(force=bool(force))

    # ------------------------------------------------------------------ export / import

    def _export_compute(self) -> Dict[str, Any]:
        state = self.store.snapshot()
        stored = state.get("last_compute_settings")
        if isinstance(stored, dict):
            return {key: stored[key] for key in DEFAULT_COMPUTE_SETTINGS if key in stored} | {
                "max_cpu_cores": int(stored.get("max_cpu_cores", 1))
            }
        try:
            _host, prefs = self._working_prefs()
        except BoincError as exc:
            raise self._rpc_error(exc) from exc
        return {key: prefs[key] for key in prefs if key not in ("ncpus",)}

    def export_config(self) -> Dict[str, Any]:
        state = self.store.snapshot()
        ui = state.get("ui", {})
        auto = _default_automation(state)
        notif = state.get("notification_prefs", {})
        return {
            "schema": "boinc-umbrel-config",
            "version": 1,
            "exported_at": _now_iso(),
            "app_version": self.settings.version,
            "ui": {
                "theme": ui.get("theme", "dark"),
                "language": ui.get("language", "it"),
            },
            "automation": {
                "idle_cpu_threshold_pct": auto["idle_cpu_threshold_pct"],
                "idle_wait_seconds": auto["idle_wait_seconds"],
                "temp_limit_c": auto["temp_limit_c"],
            },
            "notification_prefs": {
                "task_completed": bool(notif.get("task_completed", True)),
                "task_error": bool(notif.get("task_error", True)),
                "project_stuck": bool(notif.get("project_stuck", True)),
            },
            "compute": self._export_compute(),
        }

    def import_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ApiError(422, "invalid_config")
        if payload.get("schema") != "boinc-umbrel-config" or payload.get("version") != 1:
            raise ApiError(422, "invalid_config")
        compute = payload.get("compute")
        if not isinstance(compute, dict):
            raise ApiError(422, "invalid_config")
        merged = dict(compute)
        auto_in = payload.get("automation") or {}
        if auto_in is not None:
            if not isinstance(auto_in, dict):
                raise ApiError(422, "invalid_config")
            for key in ("idle_cpu_threshold_pct", "idle_wait_seconds", "temp_limit_c"):
                if key in auto_in:
                    merged[key] = auto_in[key]
        ui_updates: Dict[str, Any] = {}
        ui_in = payload.get("ui")
        if ui_in is not None:
            if not isinstance(ui_in, dict):
                raise ApiError(422, "invalid_config")
            if "theme" in ui_in:
                ui_updates["theme"] = validate_choice(ui_in["theme"], "theme", {"dark", "light"})
            if "language" in ui_in:
                ui_updates["language"] = validate_choice(ui_in["language"], "language", {"it", "en"})
        notif_updates: Dict[str, Any] = {}
        notif_in = payload.get("notification_prefs")
        if notif_in is not None:
            if not isinstance(notif_in, dict):
                raise ApiError(422, "invalid_config")
            for key in ("task_completed", "task_error", "project_stuck"):
                if key in notif_in:
                    notif_updates[key] = validate_bool(notif_in[key], key)
        # Apply UI/notification prefs only after compute validation succeeds;
        # set_compute_settings validates and applies compute atomically.
        self.set_compute_settings(merged)
        if ui_updates:
            self.store.set_section("ui", ui_updates)
        if notif_updates:
            self.store.set_section("notification_prefs", notif_updates)
        return {"ok": True, "settings": self.get_settings()}

    # ------------------------------------------------------------------ client restart helpers

    def _wait_for_client(self, timeout: float = 35.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.rpc.ping():
                return True
            time.sleep(self.settings.poll_interval)
        return False
