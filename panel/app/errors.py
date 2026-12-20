"""Application-level errors that map cleanly to HTTP responses."""

from __future__ import annotations

from typing import Any, Dict, Optional


class ApiError(Exception):
    """An error with a stable machine-readable code for the frontend."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: Optional[str] = None,
        fields: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message or code)
        self.status_code = status_code
        self.code = code
        self.message = message or code
        self.fields = fields or {}

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.fields:
            payload["fields"] = self.fields
        return payload
