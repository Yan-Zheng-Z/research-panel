import logging
import re
import threading
import traceback

_PATTERNS = [re.compile(r"sk-[A-Za-z0-9]{16,}"), re.compile(r"Bearer \S+")]
_keys: set[str] = set()
_lock = threading.Lock()
_installed = False


def register_key(key: str | None) -> None:
    """Remember an API key so its literal text is redacted from all logs."""
    if key:
        with _lock:
            _keys.add(key)


def redact(text: str) -> str:
    with _lock:
        keys = sorted(_keys, key=len, reverse=True)
    for k in keys:
        text = text.replace(k, "***")
    for p in _PATTERNS:
        text = p.sub("***", text)
    return text


def _scrub(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:  # malformed format string / args: never raise at the caller
        message = f"{record.msg} [日志参数格式化失败]"
    record.msg = redact(message)
    record.args = None
    if record.exc_info and record.exc_info[1] is not None and not record.exc_text:
        record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)))
    elif record.exc_text:
        record.exc_text = redact(record.exc_text)


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        _scrub(record)
        return True


def install(logger_root: logging.Logger) -> None:
    """Redact secrets in every log record (via the record factory) and on logger_root."""
    global _installed
    if not _installed:
        old = logging.getLogRecordFactory()

        def factory(*args, **kwargs):
            record = old(*args, **kwargs)
            _scrub(record)
            return record

        logging.setLogRecordFactory(factory)
        _installed = True
    if not any(isinstance(f, _RedactFilter) for f in logger_root.filters):
        logger_root.addFilter(_RedactFilter())
