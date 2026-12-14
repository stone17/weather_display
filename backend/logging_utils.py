"""Central logging setup: in-memory log buffer for the web UI and secret redaction."""
import itertools
import logging
import re
import threading
from collections import deque
from datetime import datetime

SECRET_QUERY_PATTERN = re.compile(
    r"(?i)\b(appid|token|api_key|apikey|key|password|passwd|secret)=([^&\s'\"]+)"
)
REDACTED = "***"


class SecretRedactingFilter(logging.Filter):
    """Masks secrets in log records: query-string style `key=value` pairs and known secret values."""

    def __init__(self):
        super().__init__()
        self._secrets = set()
        self._lock = threading.Lock()

    def set_secrets(self, values):
        """Registers concrete secret values (API keys, passwords) that must never be logged."""
        with self._lock:
            self._secrets = {str(v) for v in values if v and len(str(v)) >= 4}

    def redact(self, text: str) -> str:
        text = SECRET_QUERY_PATTERN.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            text = text.replace(secret, REDACTED)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except (TypeError, ValueError) as e:
            message = f"{record.msg} (log formatting failed: {e})"
        redacted = self.redact(message)
        if redacted != message or record.args:
            record.msg = redacted
            record.args = None
        return True


class RedactingFormatter(logging.Formatter):
    """Redacts the fully formatted record: the filter only sees the message, not exception tracebacks."""

    def __init__(self, redactor: SecretRedactingFilter, fmt=None):
        super().__init__(fmt)
        self.redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self.redactor.redact(super().format(record))


class MemoryLogHandler(logging.Handler):
    """Keeps the most recent log entries in memory so the web UI can display them."""

    def __init__(self, maxlen: int = 200, level=logging.INFO):
        super().__init__(level=level)
        self._entries = deque(maxlen=maxlen)
        self._ids = itertools.count(1)
        self._lock_entries = threading.Lock()

    def emit(self, record: logging.LogRecord):
        try:
            entry = {
                "id": next(self._ids),
                "time": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
            with self._lock_entries:
                self._entries.appendleft(entry)
        except Exception:  # logging must never raise into the caller
            self.handleError(record)

    def entries(self, since_id: int = 0, levels=None, limit: int = None):
        """Newest first. `since_id` returns only entries newer than that id."""
        with self._lock_entries:
            items = list(self._entries)
        if since_id:
            items = [e for e in items if e["id"] > since_id]
        if levels:
            wanted = {lvl.upper() for lvl in levels}
            items = [e for e in items if e["level"] in wanted]
        return items[:limit] if limit else items

    def error_count(self) -> int:
        with self._lock_entries:
            return sum(1 for e in self._entries if e["level"] in ("ERROR", "CRITICAL"))

    def clear(self):
        with self._lock_entries:
            self._entries.clear()


redaction_filter = SecretRedactingFilter()
memory_log_handler = MemoryLogHandler()
_configured = False


def setup_logging(level=logging.INFO):
    """Attaches the memory handler and redaction filter to the root logger (idempotent)."""
    global _configured
    root = logging.getLogger()
    if _configured:
        return memory_log_handler
    root.setLevel(level)
    console = logging.StreamHandler()
    console.setFormatter(RedactingFormatter(redaction_filter, "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    for handler in (console, memory_log_handler):
        handler.addFilter(redaction_filter)
        root.addHandler(handler)
    # Third-party chatter would drown the UI log viewer
    for noisy in ("matplotlib", "PIL", "urllib3", "asyncio", "multipart", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True
    return memory_log_handler
