"""Host CPU, RAM and temperature readings from /proc and /sys.

Containers share the host kernel, so /proc/stat and /proc/meminfo describe the
host's overall usage (unless lxcfs is used). /sys is mounted read-only by
Docker and may expose thermal sensors. Everything degrades gracefully when
files are unavailable.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_TEMP_INCLUDE = re.compile(
    r"(cpu|soc|core|pkg|k10|zen|acpi|thermal|gpu|nvidia|amdgpu|radeon|rockchip|mtk|exynos|bcm|rk)",
    re.IGNORECASE,
)
_TEMP_EXCLUDE = re.compile(
    r"(battery|wifi|iwl|nvme|wlan|crit|max|min|offset|trip|emergency|shutdown)",
    re.IGNORECASE,
)


class SystemMetrics:
    def __init__(self, proc_root: Path = Path("/proc")) -> None:
        self.proc_root = Path(proc_root)
        self._prev_cpu: Optional[Tuple[int, int, int]] = None  # (total, idle, timestamp-less)

    def _read_cpu_times(self) -> Optional[Tuple[int, int]]:
        try:
            first_line = (self.proc_root / "stat").read_text(encoding="utf-8", errors="replace").splitlines()[0]
        except (OSError, IndexError):
            return None
        parts = first_line.split()
        if not parts or parts[0] != "cpu":
            return None
        try:
            values = [int(v) for v in parts[1:9]]
        except ValueError:
            return None
        if len(values) < 4:
            return None
        while len(values) < 8:
            values.append(0)
        idle = values[3] + values[4]  # idle + iowait
        total = sum(values)
        return total, idle

    def sample_cpu_pct(self) -> Optional[float]:
        current = self._read_cpu_times()
        if current is None:
            return None
        total, idle = current
        previous = self._prev_cpu
        self._prev_cpu = (total, idle, 0)
        if previous is None:
            return None
        total_delta = total - previous[0]
        idle_delta = idle - previous[1]
        if total_delta <= 0:
            return None
        busy = max(0, total_delta - max(0, idle_delta))
        return round(max(0.0, min(100.0, (busy / total_delta) * 100.0)), 2)

    def sample_memory(self) -> Dict[str, Any]:
        data: Dict[str, int] = {}
        try:
            for line in (self.proc_root / "meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                parts = rest.strip().split()
                if not parts:
                    continue
                try:
                    data[key.strip()] = int(parts[0]) * 1024  # kB to bytes
                except ValueError:
                    continue
        except OSError:
            return {
                "ram_total_bytes": 0,
                "ram_used_bytes": 0,
                "ram_pct": None,
            }
        total = data.get("MemTotal", 0)
        available = data.get("MemAvailable")
        if available is None:
            available = (
                data.get("MemFree", 0)
                + data.get("Buffers", 0)
                + data.get("Cached", 0)
                + data.get("SReclaimable", 0)
            )
        used = max(0, total - max(0, available))
        pct = round((used / total) * 100.0, 2) if total > 0 else None
        return {
            "ram_total_bytes": total,
            "ram_used_bytes": used,
            "ram_pct": pct,
        }

    def sample(self) -> Dict[str, Any]:
        memory = self.sample_memory()
        return {
            "cpu_pct": self.sample_cpu_pct(),
            "ram_total_bytes": memory["ram_total_bytes"],
            "ram_used_bytes": memory["ram_used_bytes"],
            "ram_pct": memory["ram_pct"],
        }


def _normalize_temp(raw: float) -> Optional[float]:
    value = raw
    if abs(value) >= 1000:
        value /= 1000.0
    if value < -20 or value > 150:
        return None
    return round(value, 1)


class ThermalReader:
    """Read host thermal sensors from sysfs, when present and readable."""

    def __init__(self, sys_root: Path = Path("/sys")) -> None:
        self.sys_root = Path(sys_root)

    def read(self) -> Dict[str, Any]:
        sensors: List[Dict[str, Any]] = []
        thermal_dir = self.sys_root / "class" / "thermal"
        try:
            zones = sorted(thermal_dir.glob("thermal_zone*")) if thermal_dir.is_dir() else []
        except OSError:
            zones = []
        for zone in zones:
            try:
                zone_type = (zone / "type").read_text(encoding="utf-8", errors="replace").strip() or zone.name
                raw = float((zone / "temp").read_text(encoding="utf-8", errors="replace").strip())
            except (OSError, ValueError):
                continue
            label = zone_type
            if _TEMP_EXCLUDE.search(label) or not _TEMP_INCLUDE.search(label):
                continue
            value = _normalize_temp(raw)
            if value is not None:
                sensors.append({"name": f"{label} ({zone.name})", "temp_c": value})

        hwmon_dir = self.sys_root / "class" / "hwmon"
        try:
            chips = sorted(hwmon_dir.glob("hwmon*")) if hwmon_dir.is_dir() else []
        except OSError:
            chips = []
        for chip in chips:
            try:
                chip_name = (chip / "name").read_text(encoding="utf-8", errors="replace").strip() or chip.name
            except OSError:
                chip_name = chip.name
            if not _TEMP_INCLUDE.search(chip_name):
                continue
            for input_file in sorted(chip.glob("temp*_input")):
                prefix = input_file.name[: -len("_input")]
                label = chip_name
                try:
                    label_file = chip / f"{prefix}_label"
                    if label_file.exists():
                        label = f"{chip_name} {label_file.read_text(encoding='utf-8', errors='replace').strip()}"
                except OSError:
                    pass
                if _TEMP_EXCLUDE.search(label):
                    continue
                try:
                    raw = float(input_file.read_text(encoding="utf-8", errors="replace").strip())
                except (OSError, ValueError):
                    continue
                value = _normalize_temp(raw)
                if value is not None:
                    sensors.append({"name": label, "temp_c": value})

        if not sensors:
            return {
                "available": False,
                "max_c": None,
                "sensors": [],
                "reason": "no_sensors",
            }
        sensors.sort(key=lambda item: item["temp_c"], reverse=True)
        return {
            "available": True,
            "max_c": sensors[0]["temp_c"],
            "sensors": sensors[:8],
            "reason": None,
        }
