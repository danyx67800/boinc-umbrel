"""Detect notification-worthy BOINC events between polling snapshots."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any, Dict, List, Set

from .state import StateStore

MAX_STORED_EVENTS = 60
MAX_SEEN_KEYS = 2500
STUCK_COOLDOWN_SECONDS = 6 * 3600
STUCK_FAILURE_THRESHOLD = 3


class NotificationTracker:
    """Compares consecutive snapshots and records new events in StateStore."""

    def __init__(self, store: StateStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    def process(self, snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            now = time.time()
            state = self.store.snapshot()
            baseline = not bool(state.get("tracker_initialized"))
            seen: Set[str] = set(state.get("notification_seen") or [])
            cooldowns: Dict[str, float] = dict(state.get("stuck_cooldowns") or {})
            new_events: List[Dict[str, Any]] = []
            changed = False

            projects = {str(p.get("master_url", "")): p for p in snapshot.get("projects", [])}

            def project_name(url: str) -> str:
                project = projects.get(url)
                return str(project.get("project_name")) if project else url

            def mark(key: str, event: Dict[str, Any]) -> None:
                nonlocal changed
                if key in seen:
                    return
                seen.add(key)
                changed = True
                if baseline:
                    return
                event_id = hashlib.sha1(f"{key}:{now}".encode("utf-8")).hexdigest()[:12]
                event = {
                    "id": event_id,
                    "ts": int(now),
                    **event,
                    "project_name": event.get("project_name") or project_name(event.get("project_url", "")),
                }
                new_events.append(event)

            # Completed tasks (BOINC moves finished results into get_old_results).
            for row in snapshot.get("old_results", []):
                url = str(row.get("project_url", ""))
                name = str(row.get("result_name", ""))
                completed = int(float(row.get("completed_time", 0)))
                mark(
                    f"done:{url}:{name}:{completed}",
                    {
                        "type": "task_completed",
                        "severity": "info",
                        "project_url": url,
                        "task_name": name,
                        "app_name": row.get("app_name", ""),
                    },
                )
                exit_status = int(row.get("exit_status", 0))
                if exit_status != 0:
                    mark(
                        f"err:{url}:{name}",
                        {
                            "type": "task_error",
                            "severity": "error",
                            "project_url": url,
                            "task_name": name,
                            "exit_status": exit_status,
                            "stage": "completed",
                        },
                    )

            # Failed tasks still in the active results list.
            for task in snapshot.get("tasks", []):
                url = str(task.get("project_url", ""))
                name = str(task.get("name", ""))
                state_code = int(task.get("state", 0))
                exit_status = int(task.get("exit_status", 0))
                active = task.get("active_task")
                failed = state_code in (3, 7) or (
                    exit_status != 0 and active is None and state_code not in (0, 1, 2, 4, 5, 6)
                )
                if failed and state_code != 6:
                    mark(
                        f"err:{url}:{name}",
                        {
                            "type": "task_error",
                            "severity": "error",
                            "project_url": url,
                            "task_name": name,
                            "exit_status": exit_status,
                            "stage": "active",
                        },
                    )

            # Projects that repeatedly fail to reach their scheduler.
            for url, project in projects.items():
                flags = project.get("flags") or {}
                failures = max(
                    int(project.get("nrpc_failures", 0)),
                    int(project.get("master_fetch_failures", 0)),
                )
                ignored = (
                    flags.get("suspended_via_gui")
                    or flags.get("ended")
                    or flags.get("detach_when_done")
                )
                problematic = failures >= STUCK_FAILURE_THRESHOLD and not ignored
                if problematic:
                    last = float(cooldowns.get(url, 0.0))
                    if baseline:
                        if url not in cooldowns:
                            cooldowns[url] = now
                            changed = True
                    elif now - last >= STUCK_COOLDOWN_SECONDS:
                        key = f"stuck:{url}:{int(now // 3600)}:{failures}"
                        mark(
                            key,
                            {
                                "type": "project_stuck",
                                "severity": "warning",
                                "project_url": url,
                                "project_name": project.get("project_name", url),
                                "failures": failures,
                                "nrpc_failures": int(project.get("nrpc_failures", 0)),
                                "master_fetch_failures": int(project.get("master_fetch_failures", 0)),
                            },
                        )
                        cooldowns[url] = now
                else:
                    if url in cooldowns:
                        cooldowns.pop(url, None)
                        changed = True

            if baseline:
                changed = True

            if changed or not state.get("tracker_initialized"):
                trimmed_seen = sorted(seen)[-MAX_SEEN_KEYS:]
                existing = list(state.get("notifications") or [])
                merged = (new_events + existing)[:MAX_STORED_EVENTS]

                def apply(data: Dict[str, Any]) -> None:
                    data["tracker_initialized"] = True
                    data["notification_seen"] = trimmed_seen
                    data["stuck_cooldowns"] = cooldowns
                    data["notifications"] = merged

                self.store.mutate(apply)
            return new_events

    def recent(self, limit: int = 30) -> List[Dict[str, Any]]:
        state = self.store.snapshot()
        events = list(state.get("notifications") or [])
        events.sort(key=lambda e: int(e.get("ts", 0)), reverse=True)
        return events[: max(1, min(limit, 100))]
