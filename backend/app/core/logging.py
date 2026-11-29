import logging
import re
import traceback
from contextlib import contextmanager
from contextvars import ContextVar

_context = ContextVar("log_context", default={})


@contextmanager
def log_context(**values):
    token = _context.set({**_context.get(), **values})
    try:
        yield
    finally:
        _context.reset(token)


class Correlation(logging.Filter):
    def filter(self, record):
        for key in ["workspace_id", "task_id", "run_id", "job_id", "attempt_id", "trace_id"]:
            if not hasattr(record, key):
                setattr(record, key, _context.get().get(key) or "-")
        return True


class RedactSecrets(logging.Filter):
    @staticmethod
    def redact(message):
        message = re.sub(
            r"(?i)(access_token|media_token|credential|api_key|password|"
            r"ossaccesskeyid|signature|security-token|x-oss-security-token)=([^&\s]+)",
            r"\1=[REDACTED]",
            message,
        )
        message = re.sub(r"(?i)(Bearer\s+)[^\s]+", r"\1[REDACTED]", message)
        return re.sub(r"(://)[^\s/@]+:[^\s/@]+@", r"\1[REDACTED]@", message)

    def _redact_value(self, value):
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, tuple):
            return tuple(self._redact_value(item) for item in value)
        if isinstance(value, list):
            return [self._redact_value(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact_value(item) for key, item in value.items()}
        return value

    def filter(self, record):
        # Preserve the args structure: uvicorn's AccessFormatter unpacks a
        # 5-tuple (client, method, path, version, status). Replacing args with
        # () made every access log raise "not enough values to unpack".
        if isinstance(record.msg, str):
            record.msg = self.redact(record.msg)
        if record.args:
            record.args = self._redact_value(record.args)
        if record.exc_info:
            record.exc_text = self.redact("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        return True


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    for logger in [
        logging.getLogger(),
        logging.getLogger("uvicorn.access"),
        logging.getLogger("celery"),
    ]:
        logger.addFilter(Correlation())
        logger.addFilter(RedactSecrets())
        for handler in logger.handlers:
            handler.addFilter(Correlation())
            handler.addFilter(RedactSecrets())
