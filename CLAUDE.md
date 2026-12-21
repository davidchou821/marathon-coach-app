# Marathon Coach

給 Claude Code 的專案指示。

## 安全規則

- 這是**公開 repo**。絕對不要提交 API Key、`.streamlit/secrets.toml`、`.env`、`user_settings.json`、主人連結（`?owner=…`）或任何真實的訓練／健康資料；範例與測試一律用假資料（`i123456`）。
- 改到登入、Key 處理或部署方式時，同步更新 `SECURITY.md` 與 `docs/雲端部署.md`。

## 開發流程

- 在 `main` 上開發，或開分支送 PR 到 `main`。
- 改完跑 `python -m pytest -q` 與 `ruff check .`。
- 發版：同時更新 `pyproject.toml`、`marathon_coach/__init__.py` 的版號與 `CHANGELOG.md`，推送 `v` 開頭的 tag（例如 `v1.2.0`）會自動建立 GitHub Release。
