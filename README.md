# 恒指期貨每日報告（Streamlit 版）

恒指期貨每日報告第 **1、2、3** 部分，獨立 Python + Streamlit，可放 GitHub 並部署到 Streamlit Community Cloud。

1. **前一日市四度空間圖參數**（09:15–16:30）：POC／VAH／VAL、日市高低位
2. **4 日市四度空間圖參數**：最近 4 個交易日逐日參數 + 4 日合成（集齊 4 日完整 bars 先計到）
3. **恒指夜期高低位 + 本周／本月**：夜期（前一晚 17:00 – 當日 03:00）高／低／波幅／收市；本周、本月高低位同幅度（連夜期）

原則：取不到的數據一律寫「沒有」，不估數、不用恒指現貨代替期貨。

## 資料來源

- etnet 恒指期貨分時頁：即日 15 分鐘 bars、前一日摘要、夜期 AT 報價區塊
  `https://www.etnet.com.hk/www/eng/futures/index.php?subtype=HSI&tab=interval`
- HKEX 恒指期貨每日市場報告：日市 + 夜期高低位，逐日核對周／月高低
  `https://www.hkex.com.hk/eng/stat/dmstat/dayrpt/hsifYYMMDD.htm`

Market Profile：15 分鐘 TPO、每格 10 點、價值區約 70%。POC = 成交最集中的價位；VAH／VAL = 價值區上下緣。
夜期以開始日期歸屬周／月（例如 12-01 晚開始的夜期計入 12 月）。

## 本地執行

```bash
pip install -r requirements.txt
streamlit run app.py
```

不用 Streamlit 亦可出純文字報告（核心邏輯在 `hsi_core.py`，只用標準函式庫）：

```bash
python hsi_core.py              # 今日報告
python hsi_core.py --date 2026-12-16
python hsi_core.py --offline    # 只用快取
```

## 放上 GitHub

1. 在 GitHub 開新 repository（例如 `hsi-daily-report`）。
2. 把本資料夾所有檔案上傳／push 上去（可用 GitHub 網頁「Add file → Upload files」，或 git）：

```bash
git init
git add .
git commit -m "HSI daily report Streamlit app"
git branch -M main
git remote add origin https://github.com/<你的帳號>/hsi-daily-report.git
git push -u origin main
```

## 部署到 Streamlit Community Cloud

1. 去 https://share.streamlit.io ，用 GitHub 帳號登入。
2. 按 **New app**，揀你的 repository、branch `main`、Main file path 填 `app.py`。
3. 按 **Deploy**。之後每次 push 更新，app 會自動重新部署。

## 快取與限制（重要）

- `hsi_cache.json` 是種子快取（已含 2026-12-15 profile 同近期 HKEX 報告），app 執行時會更新它。
- **Streamlit Community Cloud 的檔案系統是短暫的**：app 重啟／重新部署後，執行期間累積的 bars 會消失，回到 repo 入面的種子快取。換句話說，4 日合成所需的 bars 只在同一個 app instance 存活期間累積，不能保證長期集齊。
- etnet 只有即日 15 分鐘 bars：某一日無在收市後（16:30 後）或翌朝開市前（09:15 前）擷取，該日 POC／VAH／VAL 會永久是「沒有」（高低位仍可由 HKEX 補回）。
- **已包含 GitHub Actions 定時擷取**（`.github/workflows/capture.yml`）：每個交易日 16:35 HKT（日市收市後）同 06:00 HKT（開市前）自動跑 `python hsi_core.py`，並把更新後的 `hsi_cache.json` commit 回 repo，Streamlit 之後自動重新部署讀新快取。這樣 bars 存在 repo 入面，不怕 Streamlit 重啟清走，4 日合成可以穩定累積。注意：(1) 用 GitHub 網頁 Upload files 時，隱藏資料夾 `.github` 可能不會被上傳，建議用 git push，或在網頁用「Create new file」手動建 `.github/workflows/capture.yml`；(2) GitHub 排程可能延遲幾分鐘，屬正常；(3) repo 若 60 日無活動，GitHub 可能停用排程，到 Actions 分頁重新啟用即可；(4) 亦可在 Actions 分頁手動 Run workflow 即時擷取一次。
- 首次擷取約 45 日 HKEX 報告需約 30–45 秒，之後有快取明顯較快；app 內數據快取 5 分鐘（`st.cache_data` TTL），按「重新擷取」可即時更新。
- 報告日期不是今日時，etnet 即日數據不適用，只用快取／HKEX。
- 12-14 日市低位用 HKEX 日市 22,249（舊報告 22,148 是該晚夜期低位）。

## 檔案

| 檔案 | 用途 |
|---|---|
| `app.py` | Streamlit UI（第 1、2、3 部分、指標卡、表格、下載 .txt） |
| `hsi_core.py` | 核心邏輯（擷取、Market Profile、周／月高低），亦可作 CLI |
| `hsi_cache.json` | 種子快取 |
| `requirements.txt` | Streamlit 依賴 |
| `.streamlit/config.toml` | 主題 |
| `.github/workflows/capture.yml` | GitHub Actions 定時擷取（16:35 + 06:00 HKT）並 commit 快取 |
