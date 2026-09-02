"""Security primitives for the Vikunja lanes MCP gateway."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from typing import Iterable, List, Optional

__all__ = [
    "MIN_SECRET_LEN",
    "SecretStore",
    "authenticate",
    "RedactingFilter",
    "AUTH_FAIL_REASON",
    "is_health_path",
]

MIN_SECRET_LEN = 32
AUTH_HEADER = "authorization"
BEARER_PREFIX = "bearer "
AUTH_FAIL_REASON = "Unauthorized"


class SecretStore:
    def __init__(self, secret: Optional[str] = None):
        self._secret_digest: Optional[bytes] = None
        self.configured = False
        if secret:
            self.set(secret)

    @staticmethod
    def _digest(value: bytes) -> bytes:
        return hashlib.sha256(value).digest()

    def set(self, secret: str) -> bool:
        secret = (secret or "").strip()
        if len(secret) < MIN_SECRET_LEN:
            self._secret_digest = None
            self.configured = False
            return False
        self._secret_digest = self._digest(secret.encode("utf-8"))
        self.configured = True
        return True

    def verify(self, candidate: Optional[str]) -> bool:
        if not self.configured or not self._secret_digest:
            return False
        if not candidate:
            return False
        provided = self._digest(candidate.encode("utf-8"))
        return hmac.compare_digest(provided, self._secret_digest)


def _extract_bearer(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    if value.lower().startswith(BEARER_PREFIX):
        return value[len(BEARER_PREFIX):].strip()
    return None


def authenticate(store: SecretStore, authorization_header: Optional[str]) -> bool:
    token = _extract_bearer(authorization_header)
    return store.verify(token)


def is_health_path(path: str) -> bool:
    return path in ("/health", "/healthz") or path.startswith("/health/")


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]):
        super().__init__()
        self._patterns: List[re.Pattern] = []
        for s in secrets:
            s = (s or "").strip()
            if s:
                self._patterns.append(re.compile(re.escape(s), re.IGNORECASE))
        self._patterns.append(re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/\-=]+"))
        self._patterns.append(re.compile(r"(?i)(x-grokbot-lanes-token:\s*)[^;\r\n]+"))

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        redacted = msg
        for pat in self._patterns:
            def _repl(m: "re.Match[str]") -> str:
                if m.lastindex:
                    return m.group(1) + "<redacted>"
                return "<redacted>"
            redacted = pat.sub(_repl, redacted)
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True
