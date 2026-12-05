# Kindle Oasis 天氣看板 (Kindle Oasis Weather Dashboard)

專為 **Kindle Oasis 9/10 代（7 吋，1680×1264 橫向）** 設計的繁體中文電子紙通勤天氣看板服務。  
部署於家中 NAS 後，透過固定網址 `/weather.png` 即時提供符合 Kindle `eips` 規範的 **8-bit 灰階無交錯（Non-interlaced）PNG**，一眼掌握出門、中午與下班氣候變化：

- **現在天氣總覽**：平地代表測站即時氣溫、體感溫度、高低溫、降雨機率與相對濕度
- **重點時段快覽卡**：自動鎖定接下來的關鍵通勤時段（預設 **中午 12:00**、**下班 19:00**、**晚間 22:00**，過時段自動遞補隔日出門/中午），直接標示**與現在的溫差（如 `↓3°`）**、體感溫度與降雨機率
- **未來 12 小時逐時氣溫折線圖**：每 1 小時一格，整合天氣圖示、平滑氣溫趨勢曲線與逐時降雨機率，並以黑底特別標記中午與下班時段
- **未來三天寬版預報**：精選明日、後天與大後天 3 張寬敞橫卡，完整呈現天氣描述、降雨機率與比例尺溫差橫條

![Kindle Oasis 天氣看板預覽](docs/preview.png)

---

## 自動建置 Docker Image (GitHub Actions → GHCR)

專案內建 `.github/workflows/ci-publish.yml`，只要推送至 GitHub `main` 分支或建立 `v*` 標籤，就會自動：

1. 執行單元測試與 PNG 規格檢查（`pytest`）
2. 建置 **`linux/amd64` 與 `linux/arm64` 雙架構** Docker Image
3. 推送至 GitHub Container Registry：
   ```text
   ghcr.io/simonxander/kindle-oasis-dashboard:latest
   ```

> 💡 **首次推送後的小提醒**：第一次推送產生 Package 後，若希望 NAS 免登入直接拉取 Image，可前往 GitHub 個人頁面 **Packages → `kindle-oasis-dashboard` → Package settings → Change visibility → Public**。

---

## 1. 取得中央氣象署 (CWA) API Key

1. 前往 [中央氣象署開放資料平臺](https://opendata.cwa.gov.tw/) 免費註冊並登入會員。
2. 點選右上角「會員專區」→「取得授權碼」，複製 `CWA-` 開頭的 API Key。

---

## 2. 在 NAS 上啟動服務

在 Synology Container Manager / QNAP Container Station / Portainer 使用專案的 `docker-compose.yml`：

```yaml
services:
  kindle-weather:
    image: ghcr.io/simonxander/kindle-oasis-dashboard:latest
    container_name: kindle-oasis-dashboard
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      CWA_API_KEY: "填入你的_CWA_API_KEY"
      LOCATION_NAME: "臺北市"
      NOON_HOUR: "12"
      OFFWORK_HOUR: "19"
      WIDTH: "1680"
      HEIGHT: "1264"
      ROTATE: "0"
      CACHE_TTL_SECONDS: "900"
      TZ: "Asia/Taipei"
```

啟動容器後，在瀏覽器開啟：
- 全螢幕自動更新網頁：`http://<NAS-IP>:8080/`
- 單張 PNG 圖片網址：`http://<NAS-IP>:8080/weather.png`
- 範例預覽（免 API Key 測試）：`http://<NAS-IP>:8080/weather.png?demo=1`
- 健康檢查狀態：`http://<NAS-IP>:8080/healthz`

---

## 3. 環境變數與網址參數說明

### 環境變數

| 變數名稱 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `CWA_API_KEY` | *(空)* | 中央氣象署開放資料平臺授權碼（未填時會顯示提示與範例資料） |
| `LOCATION_NAME` | `臺北市` | 全臺 22 縣市名稱（自動將「台」正規化為「臺」，如 `台北市` → `臺北市`） |
| `DISPLAY_NAME` | *(同上)* | 左上角自訂顯示標題（例如可設為 `台北 · 自宅`） |
| `STATION_NAME` | *(自動)* | 指定即時觀測站名稱（留空會自動挑選平地代表站，避開鞍部/玉山等高山站） |
| `MORNING_HOUR` | `8` | 出門重點時段（0–23，供夜間查看隔日早上或清晨顯示使用） |
| `NOON_HOUR` | `12` | 中午重點時段（0–23，預設 `12` 代表 12:00） |
| `OFFWORK_HOUR` | `19` | 下班重點時段（0–23，預設 `19` 代表 19:00，支援填 `18`、`19:00` 等格式） |
| `WIDTH` | `1680` | 畫布寬度（預設 Kindle Oasis 9/10 代橫向 1680） |
| `HEIGHT` | `1264` | 畫布高度（預設 Kindle Oasis 9/10 代橫向 1264） |
| `ROTATE` | `0` | 輸出圖片旋轉角度：`0`、`90`、`180`、`270` |
| `DARK_MODE` | `false` | 設為 `true` 可反轉為黑底白字深色模式 |
| `CACHE_TTL_SECONDS` | `900` | 氣象署 API 快取秒數（預設 15 分鐘；若網路短暫異常會自動回傳快取資料） |
| `PORT` | `8080` | 容器內 HTTP 監聽埠 |

### `/weather.png` 動態網址參數（可覆寫環境變數）

- `?location=新北市`：動態切換查詢縣市
- `?noon_hour=12&offwork_hour=19`：動態指定中午與下班時段
- `?rotate=90` 或 `?rotate=270`：將橫向畫面預先旋轉為 `1264×1680` 直向緩衝區（供越獄 Kindle `eips -g` 直接寫入螢幕）
- `?battery=85`（或 `?bat=85`）：在右上角繪製 Kindle 電量圖示與百分比
- `?invert=1`：切換深色反轉模式
- `?demo=1`：使用內建範例資料繪製
- `?refresh=1`：強制重新向氣象署抓取最新資料

---

## 4. 在 Kindle Oasis 顯示的兩種方式

1. **免越獄（內建網頁瀏覽器）**：將 Kindle Oasis 轉為橫向，開啟體驗版瀏覽器前往 `http://<NAS-IP>:8080/`（可在 Kindle 搜尋列輸入 `~ds` 停用自動休眠）。
2. **已越獄（`cron` + `eips`）**：參考 [`scripts/kindle-update.sh`](scripts/kindle-update.sh)，搭配 `?rotate=90` 或 `?rotate=270` 定時抓取並直寫電子紙螢幕。
