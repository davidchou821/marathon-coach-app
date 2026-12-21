"""讀取專案根目錄的 .env（KEY=VALUE 格式），不需額外套件。已存在的環境變數優先，不會被覆蓋。"""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: str | Path) -> dict[str, str]:
    path = Path(path)
    if not path.is_file():
        return {}
    loaded = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded
