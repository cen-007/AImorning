"""极简 .env 文件加载器（不引入 python-dotenv；不覆盖已有环境变量）。"""

from __future__ import annotations

import os
from pathlib import Path


def parse_env_lines(text: str) -> dict[str, str]:
    """解析 KEY=VALUE 文本，支持 # 注释与单/双引号，不做变量展开。"""
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key.startswith("#"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key] = value
    return result


def load_env_file(path: Path) -> int:
    """若文件存在，将其中的键值对注入 os.environ（不覆盖已存在的环境变量）。"""
    if not path.is_file():
        return 0
    loaded = 0
    for key, value in parse_env_lines(path.read_text(encoding="utf-8")).items():
        if key not in os.environ and value != "":
            os.environ[key] = value
            loaded += 1
    return loaded
