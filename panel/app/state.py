"""Small persistent JSON store for panel preferences and telemetry history."""

from __future__ import annotations

import copy
import json
import os
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict

DEFAULT_STATE: Dict[str, Any] = {
    "schema_version": 1,
    "ui": {
        "theme": "dark",
        "language": "it",
        "onboarding_dismissed": False,
    },
    "automation": {
        "idle_only": False,
        "idle_cpu_threshold_pct": 25,
        "idle_wait_seconds": 60,
        "temp_limit_c": 0,
        "gpu_enabled": False,
    },
    "notification_prefs": {
        "task_completed": True,
        "task_error": True,
        "project_stuck": True,
    },
    "notifications": [],
    "notification_seen": [],
    "tracker_initialized": False,
    "stuck_cooldowns": {},
    "holds": [],
    "managed_pause": False,
    "manual_pause": False,
    "history": [],
    "last_compute_settings": None,
}


def _deep_merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


class StateStore:
    """Thread-safe JSON state, written atomically with mode 0600."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = copy.deepcopy(DEFAULT_STATE)
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = _deep_merge(DEFAULT_STATE, raw)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # A corrupt state file must not stop the panel. Start clean.
            self._data = copy.deepcopy(DEFAULT_STATE)

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".state-", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
            os.replace(tmp_name, self.path)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def mutate(self, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
        with self._lock:
            mutator(self._data)
            self._save_locked()
            return copy.deepcopy(self._data)

    def set_section(self, section: str, values: Dict[str, Any]) -> Dict[str, Any]:
        def _apply(data: Dict[str, Any]) -> None:
            if section in ("ui", "automation", "notification_prefs"):
                data.setdefault(section, {}).update(values)
            else:
                data[section] = values

        return self.mutate(_apply)

    def save(self) -> None:
        with self._lock:
            self._save_locked()
