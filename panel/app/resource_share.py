"""Resource share updates.

BOINC's GUI RPC protocol has no operation to change an attached project's
resource share. The client reads <resource_share> from account_*.xml when it
starts. The panel therefore updates that file atomically and asks the client
to quit so its container restarts and reloads the value.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET

from .security import canonicalize_url


class ResourceShareError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def find_account_file(boinc_data_dir: Path, project_url: str) -> Optional[Path]:
    target = canonicalize_url(project_url)
    directory = Path(boinc_data_dir)
    if not directory.is_dir():
        return None
    for candidate in sorted(directory.glob("account_*.xml")):
        try:
            root = ET.fromstring(candidate.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ET.ParseError):
            continue
        master = (root.findtext("master_url") or "").strip()
        if master and canonicalize_url(master) == target:
            return candidate
    return None


def update_resource_share_file(boinc_data_dir: Path, project_url: str, share: int) -> Path:
    """Write <resource_share> into the matching account_*.xml atomically."""
    share = int(share)
    if share < 1 or share > 10000:
        raise ResourceShareError("invalid_share", "Resource share must be between 1 and 10000")
    account_file = find_account_file(boinc_data_dir, project_url)
    if account_file is None:
        raise ResourceShareError(
            "account_file_not_found",
            "No BOINC account file found for this project",
        )
    try:
        original = account_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResourceShareError("account_file_read_failed", "Cannot read BOINC account file") from exc
    if "<account" not in original:
        raise ResourceShareError("account_file_invalid", "BOINC account file is not valid")

    share_tag = f"<resource_share>{share}</resource_share>"
    prefs_open = original.find("<project_preferences>")
    prefs_close = original.find("</project_preferences>")
    if prefs_open != -1 and prefs_close != -1 and prefs_close > prefs_open:
        inner_start = prefs_open + len("<project_preferences>")
        inner = original[inner_start:prefs_close]
        if "<resource_share>" in inner:
            before, _, rest = inner.partition("<resource_share>")
            _, found, after = rest.partition("</resource_share>")
            if not found:
                raise ResourceShareError("account_file_invalid", "Malformed resource_share tag")
            new_inner = before + share_tag + after
        else:
            new_inner = "\n    " + share_tag + inner
        updated = (
            original[:inner_start] + new_inner + original[prefs_close:]
        )
    elif "<project_preferences/>" in original:
        updated = original.replace(
            "<project_preferences/>",
            f"<project_preferences>\n    {share_tag}\n</project_preferences>",
            1,
        )
    else:
        closing = original.rfind("</account>")
        if closing == -1:
            raise ResourceShareError("account_file_invalid", "Malformed account file")
        block = (
            "<project_preferences>\n"
            f"    {share_tag}\n"
            "</project_preferences>\n"
        )
        updated = original[:closing] + block + original[closing:]

    # Sanity check: the result must still be well-formed XML.
    try:
        parsed = ET.fromstring(updated)
        if (parsed.findtext("master_url") or "").strip() == "":
            raise ET.ParseError("missing master_url")
    except ET.ParseError as exc:
        raise ResourceShareError("account_file_invalid", "Edited account file is not valid XML") from exc

    try:
        mode = stat.S_IMODE(account_file.stat().st_mode)
    except OSError:
        mode = 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=".account-", suffix=".tmp", dir=str(account_file.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, account_file)
    except OSError as exc:
        raise ResourceShareError("account_file_write_failed", "Cannot write BOINC account file") from exc
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return account_file
