"""把網頁上的設定（比賽、目標、心率、排課…）存成本機 JSON，下次啟動自動帶入。"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Any


def _encode(value: Any) -> Any:
    if isinstance(value, date):
        return {"__date__": value.isoformat()}
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if "__date__" in value:
            return date.fromisoformat(value["__date__"])
        return {k: _decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode(v) for v in value]
    return value


def _parse(text: Any) -> dict[str, Any]:
    """存檔內容 → 設定 dict。內容不是我們寫的格式（損毀、被改過、巢狀過深）時一律回傳 {}，不讓程式當掉。"""
    try:
        raw = json.loads(text) if isinstance(text, str) else None
        return {str(k): _decode(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except (ValueError, TypeError, RecursionError):
        return {}


def load(path: str | Path) -> dict[str, Any]:
    try:
        return _parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}


def save(path: str | Path, values: dict[str, Any]) -> None:
    """原子寫入（先寫暫存檔再改名），避免寫到一半當機造成檔案損毀。"""
    path = Path(path)
    data = json.dumps({k: _encode(v) for k, v in values.items()}, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def merge(base: dict[str, Any], mine: dict[str, Any], theirs: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """存檔前與「別的裝置剛存的版本」合併，避免整包覆寫（逐項三方合併）。

    base：這次連線上次讀到／存下的內容；mine：這次連線現在的設定；theirs：存檔目前的內容。
    只有這次連線改過的項目（與 base 不同）才寫進存檔；其餘項目沿用 theirs，別的裝置的修改不會被舊畫面蓋掉。
    同一項兩邊都改過時，以這次連線（最後動手的人）為準。
    回傳 (要寫入的內容, 這次連線要跟著更新的項目)。
    """
    merged, incoming = dict(mine), {}
    for key, value in theirs.items():
        changed_here = key in mine and not (key in base and base[key] == mine[key])
        if not changed_here and not (key in mine and mine[key] == value):
            merged[key] = incoming[key] = value
    return merged, incoming


# ---------- 存在 intervals.icu（雲端版用：主機重啟會清掉本機檔案） ----------
# 以一則固定日期的「備註」事件保存 JSON；不是課表，不會同步到手錶。

REMOTE_EXTERNAL_ID = "mc-settings"
REMOTE_DATE = date(2020, 1, 1)
REMOTE_NAME = "Marathon Coach 設定（請勿刪除）"


def load_remote(client) -> dict[str, Any] | None:
    """讀取 intervals.icu 上的設定；沒有存過回傳 {}，讀取失敗回傳 None。"""
    try:
        events = client.events(REMOTE_DATE, REMOTE_DATE)
    except Exception:
        return None
    for ev in events or []:
        if isinstance(ev, dict) and ev.get("external_id") == REMOTE_EXTERNAL_ID:
            return _parse(ev.get("description") or "{}")
    return {}


def save_remote(client, values: dict[str, Any]) -> None:
    data = json.dumps({k: _encode(v) for k, v in values.items()}, ensure_ascii=False)
    client.upsert_events([{
        "category": "NOTE",
        "start_date_local": f"{REMOTE_DATE.isoformat()}T00:00:00",
        "name": REMOTE_NAME,
        "description": data,
        "external_id": REMOTE_EXTERNAL_ID,
    }])
