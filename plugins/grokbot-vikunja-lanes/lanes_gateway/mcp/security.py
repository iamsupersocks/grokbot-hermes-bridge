"""Log redaction for the local Vikunja lanes MCP server."""

from __future__ import annotations

import logging
import re
from typing import Iterable, List

__all__ = ["RedactingFilter"]


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]):
        super().__init__()
        self._patterns: List[re.Pattern] = []
        for s in secrets:
            s = (s or "").strip()
            if s:
                self._patterns.append(re.compile(re.escape(s), re.IGNORECASE))
        self._patterns.append(re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/\-=]+"))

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
