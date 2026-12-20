"""Minimal BOINC GUI RPC client.

The BOINC core client speaks a small XML-over-TCP protocol on port 31416.
Messages are terminated by the ASCII EOT character (0x03) and authenticated
with md5(nonce + password). This module implements only that protocol; it
never launches a shell or a subprocess.
"""

from __future__ import annotations

import hashlib
import re
import socket
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional, Tuple
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

MAX_REPLY_BYTES = 16 * 1024 * 1024
_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class BoincError(Exception):
    """Base class for BOINC RPC failures."""

    code = "boinc_error"
    status_code = 502

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        rpc_code: Optional[int] = None,
        status_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if rpc_code is not None:
            self.rpc_code = rpc_code
        if status_code is not None:
            self.status_code = status_code


class BoincUnavailableError(BoincError):
    code = "client_unavailable"
    status_code = 503


class BoincTimeoutError(BoincUnavailableError):
    code = "client_timeout"


class BoincAuthError(BoincError):
    code = "rpc_auth_failed"
    status_code = 502


class BoincRpcError(BoincError):
    code = "rpc_error"
    status_code = 502


def xml_escape(value: object) -> str:
    return escape(str(value), {'"': "&quot;", "'": "&apos;"})


def tagged(name: str, value: object) -> str:
    return f"<{name}>{xml_escape(value)}</{name}>"


def _reply_error(root: ET.Element) -> Tuple[Optional[str], Optional[int]]:
    err = root.find("error")
    if err is None:
        return None, None
    message = (err.text or "BOINC RPC error").strip()
    rpc_code = None
    match = re.match(r"^(-?\d+)\b", message)
    if match:
        try:
            rpc_code = int(match.group(1))
        except ValueError:
            rpc_code = None
    return message, rpc_code


class RpcConnection:
    """One authenticated TCP connection. Requests are strictly request/reply."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._sock.close()
            except OSError:
                pass

    def _send_and_receive(self, body: str) -> str:
        payload = (
            "<boinc_gui_rpc_request>\n"
            f"{body.strip()}\n"
            "</boinc_gui_rpc_request>\n\x03"
        ).encode("utf-8")
        try:
            self._sock.sendall(payload)
        except socket.timeout as exc:
            raise BoincTimeoutError("Timed out while sending a request to BOINC") from exc
        except OSError as exc:
            raise BoincUnavailableError("BOINC client connection failed") from exc

        buffer = bytearray()
        try:
            while True:
                end = buffer.find(b"\x03")
                if end >= 0:
                    reply = bytes(buffer[:end])
                    break
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise BoincUnavailableError("BOINC client closed the RPC connection")
                buffer.extend(chunk)
                if len(buffer) > MAX_REPLY_BYTES:
                    raise BoincRpcError("BOINC RPC reply is too large", code="rpc_reply_too_large")
        except socket.timeout as exc:
            raise BoincTimeoutError("Timed out while waiting for BOINC") from exc
        except OSError as exc:
            raise BoincUnavailableError("BOINC client connection failed") from exc

        text = reply.decode("utf-8", errors="replace").strip()
        if not text:
            raise BoincRpcError("BOINC returned an empty reply", code="rpc_empty_reply")
        return _INVALID_XML_CHARS.sub("", text)

    def call(self, body: str, *, allow_error: bool = False, allow_unauthorized: bool = False) -> ET.Element:
        text = self._send_and_receive(body)
        # Some BOINC replies (for example get_all_projects_list) start with an
        # XML declaration inside the reply wrapper. The wrapper makes it valid
        # XML, but a stray declaration inside would break ElementTree.
        text = re.sub(r"<\?xml[^>]*\?>", "", text, count=1).strip()
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise BoincRpcError(
                "BOINC returned an XML reply that could not be parsed",
                code="rpc_invalid_xml",
            ) from exc

        if root.find("unauthorized") is not None:
            if allow_unauthorized:
                return root
            raise BoincAuthError("BOINC RPC authentication failed")

        message, rpc_code = _reply_error(root)
        if message is not None and not allow_error:
            raise BoincRpcError(message, rpc_code=rpc_code)
        return root

    def authenticate(self, password: str) -> None:
        if not password:
            raise BoincAuthError(
                "GUI RPC password is not configured",
                code="rpc_password_missing",
            )
        root = self.call("<auth1/>")
        nonce_el = root.find("nonce")
        nonce = (nonce_el.text or "") if nonce_el is not None else ""
        if not nonce:
            raise BoincAuthError("BOINC did not send an authentication nonce")
        digest = hashlib.md5((nonce + password).encode("utf-8")).hexdigest()
        reply = self.call(
            f"<auth2>\n<nonce_hash>{digest}</nonce_hash>\n</auth2>",
            allow_unauthorized=True,
        )
        if reply.find("authorized") is None:
            raise BoincAuthError("BOINC rejected the GUI RPC password")


class BoincRPCClient:
    """Creates short-lived authenticated RPC sessions to the BOINC client."""

    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        *,
        timeout: float = 8.0,
    ) -> None:
        self.host = host
        self.port = int(port)
        self._password = password
        self.timeout = float(timeout)

    @contextmanager
    def session(self) -> Iterator[RpcConnection]:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except socket.timeout as exc:
            raise BoincTimeoutError("Timed out connecting to the BOINC client") from exc
        except OSError as exc:
            raise BoincUnavailableError("Cannot connect to the BOINC client") from exc
        try:
            sock.settimeout(self.timeout)
            conn = RpcConnection(sock)
            conn.authenticate(self._password)
            yield conn
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def batch(
        self,
        calls: List[Tuple[str, str]],
        *,
        allow_errors: bool = False,
    ) -> Dict[str, ET.Element]:
        results: Dict[str, ET.Element] = {}
        with self.session() as conn:
            for name, body in calls:
                results[name] = conn.call(body, allow_error=allow_errors)
        return results

    def ping(self) -> bool:
        try:
            with self.session():
                return True
        except BoincError:
            return False
