"""A local fake BOINC GUI RPC server used by tests and UI demos.

It implements the wire protocol (auth1/auth2 + 0x03-terminated XML replies)
and the subset of RPCs used by the panel, with realistic reply shapes taken
from a real BOINC 8.0.4 client.
"""

from __future__ import annotations

import hashlib
import re
import socketserver
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

ROSETTA = "https://boinc.bakerlab.org/rosetta/"
EINSTEIN = "https://einsteinathome.org/"
ASTEROIDS = "https://asteroidsathome.net/boinc/"


def _x(value: Any) -> str:
    return escape(str(value), {'"': "&quot;", "'": "&apos;"})


def _tag(name: str, value: Any) -> str:
    return f"<{name}>{_x(value)}</{name}>"


def _flag(name: str, enabled: Any) -> str:
    return f"<{name}/>" if enabled else ""


def _wrap(inner: str) -> bytes:
    return (f"<boinc_gui_rpc_reply>\n{inner}\n</boinc_gui_rpc_reply>\n\x03").encode("utf-8")


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _xml_dict(body: str) -> Tuple[str, Dict[str, Any]]:
    """Return (root_tag, flattened tag -> text/first-segment map)."""
    root = ET.fromstring(body)
    values: Dict[str, Any] = {}
    for child in list(root):
        name = _strip_ns(child.tag)
        if len(list(child)):
            for sub in list(child):
                sub_name = _strip_ns(sub.tag)
                values[sub_name] = sub.text or ""
        else:
            values[name] = (child.text or "").strip() if child.text else ""
    return _strip_ns(root.tag), values


DEFAULT_PREFS: Dict[str, Any] = {
    "run_on_batteries": 0,
    "run_if_user_active": 1,
    "run_gpu_if_user_active": 0,
    "suspend_if_no_recent_input": 0.0,
    "start_hour": 0.0,
    "end_hour": 0.0,
    "net_start_hour": 0.0,
    "net_end_hour": 0.0,
    "leave_apps_in_memory": 0,
    "confirm_before_connecting": 0,
    "work_buf_min_days": 0.1,
    "work_buf_additional_days": 0.5,
    "max_ncpus_pct": 0.0,
    "cpu_scheduling_period_minutes": 60.0,
    "disk_interval": 60.0,
    "disk_max_used_gb": 0.0,
    "disk_max_used_pct": 90.0,
    "disk_min_free_gb": 0.1,
    "vm_max_used_pct": 75.0,
    "ram_max_used_busy_pct": 50.0,
    "ram_max_used_idle_pct": 90.0,
    "idle_time_to_run": 3.0,
    "max_bytes_sec_up": 0.0,
    "max_bytes_sec_down": 0.0,
    "cpu_usage_limit": 100.0,
    "daily_xfer_limit_mb": 0.0,
    "daily_xfer_period_days": 0,
}


def _prefs_xml(prefs: Dict[str, Any]) -> str:
    lines = ["<global_preferences>"]
    for key, value in prefs.items():
        if isinstance(value, float):
            rendered = f"{value:.6f}"
        else:
            rendered = str(value)
        lines.append(f"   <{key}>{_x(rendered)}</{key}>")
    lines.append("</global_preferences>")
    return "\n".join(lines)


def _tag_or_empty(name: str, value: Any) -> str:
    if value is None or value == "":
        return f"<{name}></{name}>"
    return _tag(name, value)


def _project_xml(p: Dict[str, Any]) -> str:
    flags = p.get("flags", {})
    parts = [
        "<project>",
        _tag("master_url", p["master_url"]),
        _tag("project_name", p["project_name"]),
        _tag("symstore", p.get("symstore", "")),
        _tag("user_name", p.get("user_name", "Ada Lovelace")),
        _tag("team_name", p.get("team_name", "Umbrel Volunteers")),
        _tag("host_venue", ""),
        _tag("email_hash", "abc123"),
        _tag("user_total_credit", f"{p.get('user_total_credit', 0.0):.6f}"),
        _tag("user_expavg_credit", f"{p.get('user_expavg_credit', 0.0):.6f}"),
        _tag("host_total_credit", f"{p.get('host_total_credit', 0.0):.6f}"),
        _tag("host_expavg_credit", f"{p.get('host_expavg_credit', 0.0):.6f}"),
        _tag("nrpc_failures", p.get("nrpc_failures", 0)),
        _tag("master_fetch_failures", p.get("master_fetch_failures", 0)),
        _tag("min_rpc_time", "0.000000"),
        _tag("next_rpc_time", "0.000000"),
        _tag("resource_share", f"{p.get('resource_share', 100.0):.6f}"),
        _tag("desired_disk_usage", "0.000000"),
        _tag("sched_rpc_pending", "0"),
        _tag("last_rpc_time", str(int(time.time()) - 300)),
        _tag("njobs_success", p.get("njobs_success", 10)),
        _tag("njobs_error", p.get("njobs_error", 0)),
        _tag("scheduler_url", p["master_url"].rstrip("/") + "/cgi-bin/file_upload_handler"),
    ]
    for name in (
        "suspended_via_gui",
        "dont_request_more_work",
        "detach_when_done",
        "ended",
        "scheduler_rpc_in_progress",
        "master_url_fetch_pending",
        "attached_via_acct_mgr",
    ):
        parts.append(_flag(name, flags.get(name, False)))
    parts.append("</project>")
    return "\n".join(parts)


def _result_xml(task: Dict[str, Any]) -> str:
    active = task.get("active_task")
    parts = [
        "<result>",
        _tag("name", task["name"]),
        _tag("wu_name", task.get("wu_name", task["name"])),
        _tag("project_url", task["project_url"]),
        _tag("platform", "x86_64-pc-linux-gnu"),
        _tag("version_num", 802),
        _tag("plan_class", "sse2"),
        _tag("state", task.get("state", 2)),
        _tag("final_cpu_time", f"{task.get('final_cpu_time', 0.0):.6f}"),
        _tag("final_elapsed_time", f"{task.get('final_elapsed_time', 0.0):.6f}"),
        _tag("exit_status", task.get("exit_status", 0)),
        _tag("report_deadline", str(int(time.time()) + 5 * 86400)),
        _tag("received_time", str(int(time.time()) - 3600)),
        _tag(
            "estimated_cpu_time_remaining",
            f"{task.get('estimated_cpu_time_remaining', 1800.0):.6f}",
        ),
        _flag("project_suspended_via_gui", task.get("project_suspended_via_gui", False)),
        _tag("resources", task.get("resources", "CPU")),
    ]
    if active:
        parts.extend(
            [
                "<active_task>",
                _tag("active_task_state", active.get("active_task_state", 1)),
                _tag("app_version_num", 802),
                _tag("slot", active.get("slot", 0)),
                _tag("pid", 1234),
                _tag("scheduler_state", 2),
                _tag("checkpoint_cpu_time", f"{active.get('checkpoint_cpu_time', 100.0):.6f}"),
                _tag("fraction_done", f"{active.get('fraction_done', 0.0):.6f}"),
                _tag("current_cpu_time", f"{active.get('current_cpu_time', 0.0):.6f}"),
                _tag("elapsed_time", f"{active.get('elapsed_time', 0.0):.6f}"),
                _tag("swap_size", "0.000000"),
                _tag("working_set_size", f"{active.get('working_set_size', 256000000.0):.6f}"),
                _tag("working_set_size_smoothed", f"{active.get('working_set_size', 256000000.0):.6f}"),
                _tag("page_fault_rate", "0.000000"),
                _tag("bytes_sent", "0.000000"),
                _tag("bytes_received", "0.000000"),
                _tag("progress_rate", "0.001000"),
                "</active_task>",
            ]
        )
    parts.append("</result>")
    return "\n".join(parts)


def _old_result_xml(row: Dict[str, Any]) -> str:
    return "\n".join(
        [
            "<old_result>",
            _tag("project_url", row["project_url"]),
            _tag("result_name", row["result_name"]),
            _tag("app_name", row.get("app_name", "boinc_app")),
            _tag("exit_status", row.get("exit_status", 0)),
            _tag("elapsed_time", f"{row.get('elapsed_time', 1200.0):.6f}"),
            _tag("cpu_time", f"{row.get('cpu_time', 1180.0):.6f}"),
            _tag("completed_time", f"{row.get('completed_time', 0):.0f}"),
            _tag("create_time", f"{row.get('create_time', 0):.0f}"),
            "</old_result>",
        ]
    )


class FakeBoincState:
    def __init__(self, *, gpus: Optional[List[Dict[str, Any]]] = None) -> None:
        self.password = "test-rpc-password"
        self.cc_status: Dict[str, Any] = {
            "network_status": 2,
            "task_suspend_reason": 0,
            "task_mode": 2,
            "task_mode_perm": 2,
            "gpu_suspend_reason": 0,
            "gpu_mode": 2,
            "gpu_mode_perm": 2,
            "network_suspend_reason": 0,
            "network_mode": 2,
            "network_mode_perm": 2,
            "disallow_attach": 0,
            "simple_gui_only": 0,
            "max_event_log_lines": 2000,
        }
        self.host: Dict[str, Any] = {
            "ncpus": 4,
            "memory_bytes": 16 * 1024**3,
            "disk_total_bytes": 500 * 1024**3,
            "disk_free_bytes": 420 * 1024**3,
            "gpus": gpus or [],
        }
        self.prefs: Dict[str, Any] = dict(DEFAULT_PREFS)
        self.projects: List[Dict[str, Any]] = [
            {
                "master_url": EINSTEIN,
                "project_name": "Einstein@Home",
                "user_name": "Ada Lovelace",
                "team_name": "Umbrel Volunteers",
                "resource_share": 100.0,
                "user_total_credit": 1_234_567.89,
                "host_total_credit": 987_654.32,
                "user_expavg_credit": 12_345.67,
                "host_expavg_credit": 9_876.54,
                "nrpc_failures": 0,
                "master_fetch_failures": 0,
                "flags": {},
            },
            {
                "master_url": ROSETTA,
                "project_name": "Rosetta@home",
                "user_name": "Ada Lovelace",
                "team_name": "Umbrel Volunteers",
                "resource_share": 50.0,
                "user_total_credit": 234_567.5,
                "host_total_credit": 123_456.25,
                "user_expavg_credit": 3_456.78,
                "host_expavg_credit": 1_234.56,
                "nrpc_failures": 1,
                "master_fetch_failures": 0,
                "flags": {},
            },
        ]
        now = int(time.time())
        self.results: List[Dict[str, Any]] = [
            {
                "name": "einstein_O3AS_20261220_0001",
                "wu_name": "einstein_O3AS_20261220",
                "project_url": EINSTEIN,
                "state": 2,
                "exit_status": 0,
                "estimated_cpu_time_remaining": 2400.0,
                "resources": "CPU",
                "active_task": {
                    "active_task_state": 1,
                    "slot": 0,
                    "fraction_done": 0.427,
                    "current_cpu_time": 1822.1,
                    "elapsed_time": 1830.5,
                    "working_set_size": 256_000_000.0,
                    "checkpoint_cpu_time": 1700.0,
                },
            },
            {
                "name": "rosetta_ab_0002",
                "wu_name": "rosetta_ab",
                "project_url": ROSETTA,
                "state": 2,
                "exit_status": 0,
                "estimated_cpu_time_remaining": 900.0,
                "resources": "CPU",
                "active_task": {
                    "active_task_state": 2,
                    "slot": 1,
                    "fraction_done": 0.72,
                    "current_cpu_time": 4300.0,
                    "elapsed_time": 4400.0,
                    "working_set_size": 180_000_000.0,
                    "checkpoint_cpu_time": 4200.0,
                },
            },
            {
                "name": "rosetta_cd_0003",
                "wu_name": "rosetta_cd",
                "project_url": ROSETTA,
                "state": 2,
                "exit_status": 0,
                "estimated_cpu_time_remaining": 3600.0,
                "resources": "CPU",
                "active_task": None,
            },
        ]
        self.old_results: List[Dict[str, Any]] = [
            {
                "project_url": EINSTEIN,
                "result_name": "einstein_O3AS_prev_0009",
                "app_name": "einstein_O3AS",
                "exit_status": 0,
                "completed_time": now - 3600,
            },
            {
                "project_url": ROSETTA,
                "result_name": "rosetta_prev_0008",
                "app_name": "rosetta",
                "exit_status": 0,
                "completed_time": now - 7200,
            },
            {
                "project_url": ROSETTA,
                "result_name": "rosetta_prev_0007",
                "app_name": "rosetta",
                "exit_status": 1,
                "completed_time": now - 10800,
            },
        ]
        self.messages: List[Dict[str, Any]] = [
            {"seqno": 1, "pri": 1, "project": "", "body": "Starting BOINC client version 8.0.4 for aarch64-unknown-linux-gnu", "time": now - 86400},
            {"seqno": 2, "pri": 1, "project": EINSTEIN, "body": "Sending scheduler request: To fetch work.", "time": now - 3600},
            {"seqno": 3, "pri": 2, "project": ROSETTA, "body": "Project requested delay of 3600 seconds", "time": now - 1800},
            {"seqno": 4, "pri": 3, "project": ROSETTA, "body": "Scheduler request failed: HTTP error 500", "time": now - 900},
            {"seqno": 5, "pri": 1, "project": EINSTEIN, "body": "Finished task einstein_O3AS_prev_0009", "time": now - 300},
        ]
        self.catalog: List[Dict[str, Any]] = [
            {
                "name": "Einstein@Home",
                "url": EINSTEIN,
                "web_url": EINSTEIN,
                "general_area": "Physical Science",
                "specific_area": "Astrophysics",
                "description": "Help detect pulsars and gravitational waves.",
                "summary": "Help detect pulsars and gravitational waves.",
                "home": "University of Wisconsin-Milwaukee",
                "platforms": [
                    "x86_64-pc-linux-gnu",
                    "aarch64-unknown-linux-gnu",
                    "windows_x86_64",
                    "NVIDIA GPU",
                ],
            },
            {
                "name": "Rosetta@home",
                "url": ROSETTA,
                "web_url": ROSETTA,
                "general_area": "Biology and Medicine",
                "specific_area": "Biology",
                "description": "Study diseases such as COVID-19, HIV, malaria, cancer, and Alzheimer's.",
                "summary": "Study proteins and diseases",
                "home": "University of Washington",
                "platforms": ["x86_64-pc-linux-gnu", "aarch64-unknown-linux-gnu", "windows_x86_64"],
            },
            {
                "name": "Asteroids@home",
                "url": ASTEROIDS,
                "web_url": ASTEROIDS,
                "general_area": "Physical Science",
                "specific_area": "Astrophysics",
                "description": "Study the properties of asteroids.",
                "summary": "Study the properties of asteroids",
                "home": "Charles University in Prague",
                "platforms": ["x86_64-pc-linux-gnu", "windows_x86_64"],
            },
        ]
        self.configs: Dict[str, Dict[str, Any]] = {
            ROSETTA: {
                "name": "Rosetta@home",
                "master_url": ROSETTA,
                "min_passwd_length": 6,
                "uses_username": False,
                "account_creation_disabled": False,
                "client_account_creation_disabled": False,
                "terms_of_use": "By creating an account you agree to use your computer for scientific research.",
                "platforms": [
                    {"platform_name": "x86_64-pc-linux-gnu", "friendly_name": "Linux x64"},
                    {"platform_name": "aarch64-unknown-linux-gnu", "friendly_name": "Linux ARM64"},
                ],
            },
            EINSTEIN: {
                "name": "Einstein@Home",
                "master_url": EINSTEIN,
                "min_passwd_length": 6,
                "uses_username": False,
                "account_creation_disabled": False,
                "client_account_creation_disabled": False,
                "terms_of_use": "",
                "platforms": [{"platform_name": "x86_64-pc-linux-gnu", "friendly_name": "Linux x64"}],
            },
            ASTEROIDS: {
                "name": "Asteroids@home",
                "master_url": ASTEROIDS,
                "min_passwd_length": 6,
                "uses_username": True,
                "account_creation_disabled": True,
                "client_account_creation_disabled": True,
                "terms_of_use": "",
                "platforms": [{"platform_name": "x86_64-pc-linux-gnu", "friendly_name": "Linux x64"}],
            },
        }
        self.accounts: Dict[Tuple[str, str], Dict[str, str]] = {
            (ROSETTA, "ada@example.com"): {
                "password": "secret123",
                "authenticator": "a" * 32,
                "user_name": "Ada",
            },
            (EINSTEIN, "ada@example.com"): {
                "password": "secret123",
                "authenticator": "b" * 32,
                "user_name": "Ada",
            },
        }
        self.running = True
        self.quit_count = 0
        self.account_dir: Optional[str] = None
        self.pending_config: Optional[Dict[str, Any]] = None
        self.pending_account: Optional[Dict[str, Any]] = None
        self.pending_attach: Optional[Dict[str, Any]] = None
        self.polls: Dict[str, int] = {}

    def add_message(self, body: str, *, project: str = "", pri: int = 1) -> None:
        seq = max((m["seqno"] for m in self.messages), default=0) + 1
        self.messages.append(
            {"seqno": seq, "pri": pri, "project": project, "body": body, "time": int(time.time())}
        )

    def find_project(self, url: str) -> Optional[Dict[str, Any]]:
        target = url.rstrip("/").lower()
        for project in self.projects:
            if project["master_url"].rstrip("/").lower() == target:
                return project
        return None

    def reload_shares(self) -> None:
        if not self.account_dir:
            return
        from pathlib import Path

        for path in Path(self.account_dir).glob("account_*.xml"):
            try:
                root = ET.fromstring(path.read_text(encoding="utf-8"))
            except (OSError, ET.ParseError):
                continue
            url = root.findtext("master_url") or ""
            share = root.findtext(".//project_preferences/resource_share")
            project = self.find_project(url)
            if project is not None and share:
                try:
                    project["resource_share"] = float(share)
                except ValueError:
                    pass


class FakeBoincServer:
    """Threaded TCP server. Use start()/stop() and .port."""

    def __init__(self, state: Optional[FakeBoincState] = None) -> None:
        self.state = state or FakeBoincState()
        self._server: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: int = 0
        self._lock = threading.RLock()

    def start(self) -> "FakeBoincServer":
        outer = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                authed = False
                nonce = ""
                buffer = b""
                while outer.state.running:
                    try:
                        chunk = self.request.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buffer += chunk
                    while b"\x03" in buffer:
                        raw, _, buffer = buffer.partition(b"\x03")
                        text = raw.decode("utf-8", errors="replace").strip()
                        if not text:
                            continue
                        reply, authed, nonce = outer._dispatch(text, authed, nonce)
                        if reply is not None:
                            try:
                                self.request.sendall(reply)
                            except OSError:
                                return

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._server = Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        self.state.running = False
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _dispatch(self, text: str, authed: bool, nonce: str) -> Tuple[Optional[bytes], bool, str]:
        with self._lock:
            state = self.state
            try:
                root = ET.fromstring(text)
            except ET.ParseError:
                return _wrap("<error>bad request</error>"), authed, nonce
            if _strip_ns(root.tag) != "boinc_gui_rpc_request":
                return _wrap("<error>missing boinc_gui_rpc_request tag</error>"), authed, nonce
            children = list(root)
            if not children:
                return _wrap("<error>missing request</error>"), authed, nonce
            request = children[0]
            op = _strip_ns(request.tag)
            # flatten request values
            values: Dict[str, Any] = {}
            for child in list(request):
                name = _strip_ns(child.tag)
                if len(list(child)):
                    for sub in list(child):
                        values[_strip_ns(sub.tag)] = sub.text or ""
                else:
                    values[name] = (child.text or "").strip() if child.text else ""
            if op == "auth1":
                nonce = f"{time.time():.6f}"
                return _wrap(f"<nonce>{nonce}</nonce>"), authed, nonce
            if op == "auth2":
                expected = hashlib.md5((nonce + state.password).encode()).hexdigest()
                if str(values.get("nonce_hash", "")).lower() == expected:
                    return _wrap("<authorized/>"), True, nonce
                return _wrap("<unauthorized/>"), False, nonce
            if not authed:
                return _wrap("<unauthorized/>"), authed, nonce
            body = self._handle_op(op, values, request)
            if body is None:
                return None, authed, nonce
            return _wrap(body), authed, nonce

    def _handle_op(self, op: str, values: Dict[str, Any], request: ET.Element) -> Optional[str]:
        state = self.state

        def poll_gate(kind: str) -> bool:
            count = state.polls.get(kind, 0)
            if count < 1:
                state.polls[kind] = count + 1
                return True
            state.polls[kind] = 0
            return False

        if op == "exchange_versions":
            return "<server_version><major>8</major><minor>0</minor><release>4</release></server_version>"
        if op == "get_cc_status":
            inner = "".join(f"<{k}>{_x(v)}</{k}>" for k, v in state.cc_status.items())
            return f"<cc_status>\n{inner}\n</cc_status>"
        if op == "set_run_mode":
            for mode, code in (("always", 1), ("auto", 2), ("never", 3), ("restore", 4)):
                if request.find(mode) is not None:
                    if code == 4:
                        code = 2
                    state.cc_status["task_mode"] = code
                    state.cc_status["task_mode_perm"] = code
                    return "<success/>"
            return "<error>Missing mode</error>"
        if op == "set_gpu_mode":
            for mode, code in (("always", 1), ("auto", 2), ("never", 3), ("restore", 4)):
                if request.find(mode) is not None:
                    if code == 4:
                        code = 2
                    state.cc_status["gpu_mode"] = code
                    state.cc_status["gpu_mode_perm"] = code
                    return "<success/>"
            return "<error>Missing mode</error>"
        if op == "get_global_prefs_working":
            return _prefs_xml(state.prefs)
        if op == "get_global_prefs_override":
            return "<error>no prefs override file</error>"
        if op == "get_global_prefs_file":
            return "<error>no global prefs file</error>"
        if op == "set_global_prefs_override":
            # Extract inner <global_preferences> element text
            match = re.search(r"<global_preferences>.*?</global_preferences>", ET.tostring(request, encoding="unicode"), re.S)
            if not match:
                return "<error>missing prefs</error>"
            try:
                prefs_el = ET.fromstring(match.group(0))
            except ET.ParseError:
                return "<error>bad prefs xml</error>"
            for key in DEFAULT_PREFS:
                child = prefs_el.find(key)
                if child is not None and child.text is not None:
                    if isinstance(DEFAULT_PREFS[key], int) and not isinstance(DEFAULT_PREFS[key], bool):
                        try:
                            state.prefs[key] = int(float(child.text))
                        except ValueError:
                            pass
                    else:
                        try:
                            state.prefs[key] = float(child.text)
                        except ValueError:
                            pass
            return "<success/>"
        if op == "read_global_prefs_override":
            return "<success/>"
        if op == "get_host_info":
            host = state.host
            gpus_xml = ""
            for index, gpu in enumerate(host.get("gpus", [])):
                gpus_xml += (
                    f"<coproc_{'cuda' if gpu.get('type', 'cuda') == 'cuda' else gpu.get('type', 'cuda')}>"
                    f"{_tag('count', gpu.get('count', 1))}"
                    f"{_tag('name', gpu.get('name', 'GPU'))}"
                    f"{_tag('available_ram', 1024 ** 3)}"
                    f"{_tag('have_opencl', 1)}"
                    "</coproc_cuda>"
                )
            count = sum(int(g.get("count", 1)) for g in host.get("gpus", []))
            memory = f"{host['memory_bytes']:.6f}"
            disk_total = f"{host['disk_total_bytes']:.6f}"
            disk_free = f"{host['disk_free_bytes']:.6f}"
            return (
                "<host_info>\n"
                f"{_tag('timezone', 0)}{_tag('domain_name', 'umbrel')}"
                f"{_tag('host_cpid', 'testcpid')}{_tag('p_ncpus', host['ncpus'])}"
                f"{_tag('p_vendor', 'ARM')}{_tag('p_model', 'Neoverse')}"
                f"{_tag('p_fpops', 1_000_000_000)}{_tag('m_nbytes', memory)}"
                f"{_tag('m_cache', -1)}{_tag('m_swap', 0)}"
                f"{_tag('d_total', disk_total)}{_tag('d_free', disk_free)}"
                f"{_tag('os_name', 'Linux Ubuntu')}{_tag('os_version', 'Ubuntu 24.04')}"
                f"{_tag('n_usable_coprocs', count)}"
                f"<coprocs>{gpus_xml}</coprocs>"
                "</host_info>"
            )
        if op == "get_project_status":
            projects = "\n".join(_project_xml(p) for p in state.projects)
            return f"<projects>\n{projects}\n</projects>"
        if op == "get_results":
            active_only = str(values.get("active_only", "0")).strip() == "1"
            rows = [t for t in state.results if t.get("active_task")] if active_only else state.results
            return "<results>\n" + "\n".join(_result_xml(t) for t in rows) + "\n</results>"
        if op == "get_old_results":
            rows = sorted(state.old_results, key=lambda r: r.get("completed_time", 0), reverse=True)
            return "<old_results>\n" + "\n".join(_old_result_xml(r) for r in rows) + "\n</old_results>"
        if op == "get_statistics":
            return "<statistics>\n</statistics>"
        if op == "get_disk_usage":
            total = state.host["disk_total_bytes"]
            free = state.host["disk_free_bytes"]
            allowed = min(total * 0.9, free * 0.95)
            return (
                "<disk_usage_summary>\n"
                f"{_tag('d_total', f'{total:.6f}')}{_tag('d_free', f'{free:.6f}')}"
                f"{_tag('d_boinc', 12345678.0)}{_tag('d_allowed', f'{allowed:.6f}')}"
                "</disk_usage_summary>"
            )
        if op == "get_messages":
            try:
                seqno = int(float(values.get("seqno", 0) or 0))
            except ValueError:
                seqno = 0
            msgs = [m for m in state.messages if m["seqno"] > seqno]
            parts = ["<msgs>"]
            for m in msgs:
                body = str(m["body"]).replace("]]>", "]]]]><![CDATA[>")
                parts.append(
                    "<msg>\n"
                    f"{_tag('project', m.get('project', ''))}\n"
                    f"{_tag('pri', m.get('pri', 1))}\n"
                    f"{_tag('seqno', m['seqno'])}\n"
                    f"<body><![CDATA[{body}]]></body>\n"
                    f"{_tag('time', m.get('time', int(time.time())))}\n"
                    "</msg>"
                )
            parts.append("</msgs>")
            return "\n".join(parts)
        if op == "get_all_projects_list":
            parts = ["<projects>"]
            for entry in state.catalog:
                platforms = "".join(f"<name>{_x(p)}</name>" for p in entry.get("platforms", []))
                parts.append(
                    "<project>\n"
                    f"{_tag('name', entry['name'])}{_tag('id', 1)}{_tag('url', entry['url'])}"
                    f"{_tag('web_url', entry.get('web_url', entry['url']))}"
                    f"{_tag('general_area', entry.get('general_area', ''))}"
                    f"{_tag('specific_area', entry.get('specific_area', ''))}"
                    f"<description><![CDATA[{entry.get('description', '')}]]></description>"
                    f"{_tag('home', entry.get('home', ''))}"
                    f"<platforms>{platforms}</platforms>"
                    f"<summary>{_x(entry.get('summary', ''))}</summary>"
                    "</project>"
                )
            parts.append("</projects>")
            return "\n".join(parts)
        if op == "get_project_config":
            url = str(values.get("url", ""))
            config = state.configs.get(url.rstrip("/") + "/")
            state.polls["config"] = 0
            state.pending_config = config
            return "<success/>" if config else "<error>no project config</error>"
        if op == "get_project_config_poll":
            if poll_gate("config"):
                return "<project_config>\n<error_num>-204</error_num>\n</project_config>"
            config = state.pending_config
            if not config:
                return "<project_config>\n<error_num>-112</error_num>\n</project_config>"
            platforms = "".join(
                "<platform>"
                f"{_tag('platform_name', p['platform_name'])}"
                f"{_tag('user_friendly_name', p.get('friendly_name', ''))}"
                "</platform>"
                for p in config.get("platforms", [])
            )
            terms = config.get("terms_of_use", "")
            terms_xml = f"<terms_of_use>{_x(terms)}</terms_of_use>" if terms else ""
            return (
                "<project_config>\n"
                f"{_tag('name', config['name'])}{_tag('master_url', config['master_url'])}"
                f"{_tag('min_passwd_length', config.get('min_passwd_length', 6))}"
                f"{_tag('account_creation_disabled', 1 if config.get('account_creation_disabled') else 0)}"
                f"{_tag('client_account_creation_disabled', 1 if config.get('client_account_creation_disabled') else 0)}"
                f"{_tag('uses_username', 1 if config.get('uses_username') else 0)}"
                f"{_tag('sched_stopped', 0)}{_tag('web_stopped', 0)}"
                f"{terms_xml}<platforms>{platforms}</platforms>"
                "</project_config>"
            )
        if op == "lookup_account":
            url = str(values.get("url", ""))
            email = str(values.get("email_addr", "")).lower()
            passwd_hash = str(values.get("passwd_hash", ""))
            account = state.accounts.get((url, email))
            state.polls["lookup"] = 0
            stored_hash = ""
            if account:
                stored_hash = account.get("password_hash") or hashlib.md5(
                    (account.get("password", "") + email).encode()
                ).hexdigest()
            if account and stored_hash == passwd_hash:
                state.pending_account = {"error_num": 0, "authenticator": account["authenticator"]}
            elif account:
                state.pending_account = {"error_num": -206, "error_msg": "Invalid password"}
            else:
                state.pending_account = {"error_num": -136, "error_msg": "Account not found"}
            return "<success/>"
        if op == "lookup_account_poll":
            if poll_gate("lookup"):
                return "<account_out><error_num>-204</error_num></account_out>"
            result = state.pending_account or {"error_num": -112, "error_msg": "no lookup"}
            return (
                "<account_out>\n"
                f"{_tag('error_num', result.get('error_num', 0))}"
                f"{_tag('error_msg', result.get('error_msg', ''))}"
                f"{_tag('authenticator', result.get('authenticator', ''))}"
                "</account_out>"
            )
        if op == "create_account":
            url = str(values.get("url", ""))
            email = str(values.get("email_addr", "")).lower()
            user_name = str(values.get("user_name", ""))
            passwd_hash = str(values.get("passwd_hash", ""))
            config = state.configs.get(url, {})
            state.polls["create"] = 0
            if config.get("client_account_creation_disabled"):
                state.pending_account = {"error_num": -208, "error_msg": "Account creation disabled"}
            elif (url, email) in state.accounts:
                state.pending_account = {"error_num": -207, "error_msg": "Email address already in use"}
            elif len(str(values.get("passwd_hash", ""))) != 32:
                state.pending_account = {"error_num": -112, "error_msg": "Bad request"}
            else:
                key = uuid.uuid4().hex
                state.accounts[(url, email)] = {
                    "authenticator": key,
                    "user_name": user_name,
                    # Store the hash in a private field for later logins.
                    "password": "",
                    "password_hash": passwd_hash,
                }
                state.pending_account = {"error_num": 0, "error_msg": "", "authenticator": key}
            return "<success/>"
        if op == "create_account_poll":
            if poll_gate("create"):
                return "<account_out><error_num>-204</error_num></account_out>"
            result = state.pending_account or {"error_num": -112, "error_msg": "no create"}
            return (
                "<account_out>\n"
                f"{_tag('error_num', result.get('error_num', 0))}"
                f"{_tag('error_msg', result.get('error_msg', ''))}"
                f"{_tag('authenticator', result.get('authenticator', ''))}"
                "</account_out>"
            )
        if op == "project_attach":
            url = str(values.get("project_url", ""))
            auth = str(values.get("authenticator", ""))
            name = str(values.get("project_name", ""))
            if not url or not auth:
                return "<error>Missing URL or authenticator</error>"
            if state.find_project(url) is not None:
                return "<error>Already attached to project</error>"
            if not name:
                name = state.configs.get(url, {}).get("name", url)
            state.projects.append(
                {
                    "master_url": url,
                    "project_name": name,
                    "user_name": "Ada Lovelace",
                    "team_name": "",
                    "resource_share": 100.0,
                    "user_total_credit": 0.0,
                    "host_total_credit": 0.0,
                    "nrpc_failures": 0,
                    "master_fetch_failures": 0,
                    "flags": {},
                }
            )
            state.polls["attach"] = 0
            state.pending_attach = {"error_num": 0, "messages": []}
            state.add_message(f"Fetching configuration file from {url}get_project_config.php")
            return "<success/>"
        if op == "project_attach_poll":
            if poll_gate("attach"):
                return "<project_attach_reply><error_num>-204</error_num></project_attach_reply>"
            result = state.pending_attach or {"error_num": 0, "messages": []}
            msgs = "".join(_tag("message", m) for m in result.get("messages", []))
            return f"<project_attach_reply>{msgs}{_tag('error_num', result.get('error_num', 0))}</project_attach_reply>"
        if op in (
            "project_detach",
            "project_reset",
            "project_update",
            "project_suspend",
            "project_resume",
            "project_nomorework",
            "project_allowmorework",
            "project_detach_when_done",
            "project_dont_detach_when_done",
        ):
            url = str(values.get("project_url", ""))
            project = state.find_project(url)
            if project is None:
                return "<error>no such project</error>"
            flag_map = {
                "project_suspend": ("suspended_via_gui", True),
                "project_resume": ("suspended_via_gui", False),
                "project_nomorework": ("dont_request_more_work", True),
                "project_allowmorework": ("dont_request_more_work", False),
                "project_detach_when_done": ("detach_when_done", True),
                "project_dont_detach_when_done": ("detach_when_done", False),
            }
            if op == "project_detach":
                state.projects = [p for p in state.projects if p is not project]
                state.results = [t for t in state.results if t["project_url"] != project["master_url"]]
                state.add_message(f"Project {project['project_name']} detached")
            elif op in flag_map:
                key, value = flag_map[op]
                project.setdefault("flags", {})[key] = value
                state.add_message(f"Project {project['project_name']}: {op} requested")
            else:
                state.add_message(f"Project {project['project_name']}: {op} requested")
            return "<success/>"
        if op in ("suspend_result", "resume_result", "abort_result"):
            url = str(values.get("project_url", ""))
            name = str(values.get("name", ""))
            task = next(
                (t for t in state.results if t["name"] == name and t["project_url"].rstrip("/") == url.rstrip("/")),
                None,
            )
            if task is None:
                return "<error>No such task</error>"
            if op == "suspend_result" and task.get("active_task"):
                task["active_task"]["active_task_state"] = 2
            elif op == "resume_result" and task.get("active_task"):
                task["active_task"]["active_task_state"] = 1
            elif op == "abort_result":
                state.results = [t for t in state.results if t is not task]
                state.old_results.append(
                    {
                        "project_url": task["project_url"],
                        "result_name": task["name"],
                        "app_name": task["name"],
                        "exit_status": -197,
                        "completed_time": time.time(),
                    }
                )
            return "<success/>"
        if op == "quit":
            state.quit_count += 1
            state.reload_shares()
            return "<success/>"
        return f"<error>unrecognized op: {_x(op)}</error>"


def demo_state() -> FakeBoincState:
    """State used by demo mode and screenshots (includes a GPU for the UI)."""
    state = FakeBoincState(gpus=[{"type": "cuda", "name": "NVIDIA GeForce RTX 4060", "count": 1}])
    return state
