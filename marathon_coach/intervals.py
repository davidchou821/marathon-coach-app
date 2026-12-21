"""intervals.icu REST API 客戶端（個人 API Key，Basic Auth：帳號固定為 'API_KEY'）。

API 文件（Swagger UI）：https://intervals.icu/api/v1/docs/swagger-ui/index.html
個人 Key 限制：每日 5000 次、每 15 分鐘 2500 次；逐秒串流會快取在本機以節省額度。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://intervals.icu/api/v1"
DEFAULT_CACHE_DIR = Path(os.environ.get("MARATHON_COACH_CACHE", Path.home() / ".cache" / "marathon-coach"))


# 活動沒有逐秒資料（手動輸入、還在處理中）時，也把「空的結果」快取起來，這段時間內不再重複請求；
# 過期後才再問一次（剛上傳的活動可能稍後才有資料）
EMPTY_STREAMS_TTL_S = 6 * 3600

SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

# wellness 只留程式用得到的欄位：intervals.icu 還會回傳體重、睡眠、HRV、生理期、備註等，不需要也不該進快取
WELLNESS_FIELDS = ("id", "ctl", "atl", "restingHR", "vo2max")


class IntervalsError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code  # intervals.icu 回應的 HTTP 狀態碼；連不上時為 None


class IntervalsClient:
    def __init__(
        self,
        api_key: str,
        athlete_id: str,
        cache_dir: Path | None = DEFAULT_CACHE_DIR,
        session: requests.Session | None = None,
        timeout: float = 30.0,
    ):
        if not api_key or not athlete_id:
            raise ValueError("api_key and athlete_id are required")
        # Athlete ID 會放進 API 路徑與快取資料夾名稱：只接受英數、底線與連字號，避免被用來改寫請求路徑
        if not SAFE_ID.fullmatch(str(athlete_id)):
            raise IntervalsError("Athlete ID 格式不正確：應該是 intervals.icu 設定頁上 i 開頭的那串（例如 i123456）")
        self.athlete_id = athlete_id
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.auth = ("API_KEY", api_key)

    def _request(self, method: str, path: str, *, writing: bool = False, ok_statuses: tuple[int, ...] = (), **kwargs: Any) -> requests.Response:
        """送出請求並把常見的失敗轉成看得懂的 IntervalsError（讀取、寫入、刪除共用同一套處理）。"""
        try:
            resp = getattr(self.session, method.lower())(f"{BASE_URL}{path}", timeout=self.timeout, **kwargs)
        except requests.RequestException as e:
            raise IntervalsError(f"無法連線到 intervals.icu，請確認網路連線：{e.__class__.__name__}") from e
        if resp.status_code in (401, 403):
            raise IntervalsError(
                "intervals.icu 拒絕寫入：請確認 API Key 正確且有權限" if writing else "intervals.icu 驗證失敗：請確認 API Key 與 Athlete ID"
            )
        if resp.status_code == 429:
            raise IntervalsError("intervals.icu 請求次數超過上限，請稍後再試")
        if not resp.ok and resp.status_code not in ok_statuses:
            raise IntervalsError(f"intervals.icu 回應 {resp.status_code}: {resp.text[:200]}", resp.status_code)
        return resp

    @staticmethod
    def _json(resp: requests.Response) -> Any:
        try:
            return resp.json()
        except ValueError as e:  # 回應不是 JSON（例如維護頁面）
            raise IntervalsError("intervals.icu 回應的格式無法解析，請稍後再試") from e

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._json(self._request("GET", path, params=params))

    def _post(self, path: str, payload: Any, params: dict[str, Any] | None = None) -> Any:
        resp = self._request("POST", path, writing=True, json=payload, params=params)
        return self._json(resp) if resp.content else None

    def upsert_events(self, events: list[dict[str, Any]]) -> Any:
        """新增或更新行事曆事件；以 external_id 比對，重複推送不會產生重複課表。"""
        return self._post(f"/athlete/{self.athlete_id}/events/bulk", events, {"upsert": "true"})

    def events(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        return self._get(
            f"/athlete/{self.athlete_id}/events", {"oldest": oldest.isoformat(), "newest": newest.isoformat()}
        )

    def delete_event(self, event_id: Any) -> None:
        self._request("DELETE", f"/athlete/{self.athlete_id}/events/{event_id}", writing=True, ok_statuses=(404,))  # 已經不在就當作刪好了

    def sync_events(
        self, events: list[dict[str, Any]], oldest: date, newest: date, prefix: str, rebuild: bool = False
    ) -> tuple[int, int]:
        """推送課表並清掉區間內「本工具推過、但已不在計劃中」的舊課（只動 external_id 以 prefix 開頭的事件）。

        rebuild=True 時，本工具推過的課全部先刪除再新建：intervals.icu 只在「新建」時把課表傳到 Garmin，
        單純更新不會重傳（例如補設閾值配速後，手錶上仍沒有配速目標）。
        回傳 (新增或更新數, 刪除數)。
        """
        wanted = {e["external_id"] for e in events}
        stale = [
            e for e in self.events(oldest, newest)
            if str(e.get("external_id") or "").startswith(prefix) and (rebuild or e.get("external_id") not in wanted)
        ]
        if rebuild:
            for e in stale:
                self.delete_event(e["id"])
            if events:
                try:
                    self.upsert_events(events)
                except IntervalsError as e:
                    if stale:  # 先刪後建沒辦法一次完成：講清楚現在的狀態，再推一次就會補回來
                        raise IntervalsError(f"舊的課表已經刪除，但重新建立失敗，行事曆上暫時沒有這些課；請再推送一次。（{e}）") from e
                    raise
            return len(events), sum(e.get("external_id") not in wanted for e in stale)
        if events:
            self.upsert_events(events)
        for e in stale:
            self.delete_event(e["id"])
        return len(events), len(stale)

    def athlete(self) -> dict[str, Any]:
        return self._get(f"/athlete/{self.athlete_id}")

    def activities(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        return self._get(
            f"/athlete/{self.athlete_id}/activities",
            {"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        )

    def wellness(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        rows = self._get(
            f"/athlete/{self.athlete_id}/wellness",
            {"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        )
        if not isinstance(rows, list):
            return []
        return [{k: row[k] for k in WELLNESS_FIELDS if k in row} for row in rows if isinstance(row, dict)]

    def _stream_cache_file(self, activity_id: str) -> Path | None:
        """快取檔路徑：streams/<Athlete ID>/<活動 ID>.json，每個帳號各自一個資料夾，不同使用者不會讀到彼此的快取。

        活動 ID 來自 API 回應，只接受英數、底線與連字號，避免被當成路徑（../）寫到快取資料夾以外。
        """
        if not self.cache_dir or not SAFE_ID.fullmatch(str(activity_id)):
            return None
        return self.cache_dir / "streams" / self.athlete_id / f"{activity_id}.json"

    def clear_stream_cache(self) -> None:
        """刪掉這個帳號在伺服器上暫存的逐秒資料（多人模式訪客登出時用）。"""
        if self.cache_dir:
            shutil.rmtree(self.cache_dir / "streams" / self.athlete_id, ignore_errors=True)

    def has_cached_streams(self, activity_id: str) -> bool:
        f = self._stream_cache_file(activity_id)
        if not f:
            return False
        try:
            st = f.stat()
        except OSError:
            return False
        return st.st_size > len("{}") or self._empty_is_fresh(f)

    @staticmethod
    def _empty_is_fresh(cache_file: Path) -> bool:
        try:
            return time.time() - cache_file.stat().st_mtime < EMPTY_STREAMS_TTL_S
        except OSError:
            return False

    def streams(self, activity_id: str, types: tuple[str, ...] = ("time", "distance", "heartrate")) -> dict[str, list]:
        """回傳 {串流類型: 資料陣列}。已完成的活動串流不會變動，因此永久快取；沒有資料的活動只快取 EMPTY_STREAMS_TTL_S。"""
        cache_file = self._stream_cache_file(activity_id)
        if cache_file and cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text())
            except (OSError, ValueError):
                cached = None  # 快取檔損毀或寫到一半：當作沒有快取，重新下載
            if isinstance(cached, dict) and all(t in cached for t in types if t != "heartrate"):
                return cached
            if cached == {} and self._empty_is_fresh(cache_file):
                return {}  # 上次問過，這筆活動沒有逐秒資料

        raw = self._get(f"/activity/{activity_id}/streams", {"types": ",".join(types)})
        result = parse_streams(raw)

        if cache_file:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # 先寫暫存檔再改名：同時有兩個連線下載、或寫到一半中斷時，不會留下壞掉的快取檔
                fd, tmp = tempfile.mkstemp(dir=cache_file.parent, prefix=".stream-", suffix=".json")
                with os.fdopen(fd, "w") as f:
                    json.dump(result, f)
                os.replace(tmp, cache_file)
            except OSError:
                pass  # 快取寫不進去（唯讀或磁碟滿）不影響使用
        return result


def safe_streams(client: IntervalsClient, activity_id: str) -> dict[str, list]:
    """單筆活動抓取失敗（例如 Strava 來源、已刪除）時回傳空資料，不中斷整體分析。"""
    try:
        return client.streams(activity_id)
    except IntervalsError:
        return {}


def parse_streams(raw: Any) -> dict[str, list]:
    """API 回傳 [{'type': 'time', 'data': [...]}, ...]；也接受 {type: data} 格式。"""
    if isinstance(raw, dict):
        return {k: v for k, v in raw.items() if isinstance(v, list)}
    out: dict[str, list] = {}
    for item in raw or []:
        if isinstance(item, dict) and "type" in item and isinstance(item.get("data"), list):
            out[item["type"]] = item["data"]
    return out
