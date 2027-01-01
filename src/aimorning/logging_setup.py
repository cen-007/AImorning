"""stderr 日志配置与敏感环境变量自动脱敏。"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterable

SENSITIVE_SUFFIXES = ("_KEY", "_TOKEN", "_AUTH_CODE", "_SECRET", "_PASSWORD")


def collect_secret_values(env: dict[str, str] | None = None) -> list[str]:
    source = env if env is not None else dict(os.environ)
    values = [
        val
        for key, val in source.items()
        if val and any(key.upper().endswith(suffix) for suffix in SENSITIVE_SUFFIXES)
    ]
    # 长串优先替换，避免短前缀先替换破坏脱敏完整性
    return sorted(set(values), key=len, reverse=True)


class SecretRedactingFilter(logging.Filter):
    """将日志消息中的敏感凭据值统一替换为 ***。"""

    def __init__(self, secrets: Iterable[str] | None = None) -> None:
        super().__init__()
        self._secrets = list(secrets) if secrets is not None else None

    def _active_secrets(self) -> list[str]:
        if self._secrets is not None:
            return self._secrets
        return collect_secret_values()

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        secrets = self._active_secrets()
        if secrets:
            for secret in secrets:
                if secret and secret in msg:
                    msg = msg.replace(secret, "***")
            record.msg = msg
            record.args = ()
        return True


_VALID_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def setup_logging(*, level: str = "INFO", verbose: bool = False) -> None:
    resolved_level = (
        logging.DEBUG
        if verbose
        else _VALID_LOG_LEVELS.get(str(level or "INFO").strip().upper(), logging.INFO)
    )
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    )
    handler.addFilter(SecretRedactingFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(resolved_level)
    root.addHandler(handler)
