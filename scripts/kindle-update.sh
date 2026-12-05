#!/bin/sh
# 適用於已越獄 (Jailbroken) Kindle Oasis 的定時更新腳本範例
# 可放入 /mnt/us/weather/kindle-update.sh 並透過 cron 每 30 分鐘執行一次：
# */30 * * * * /mnt/us/weather/kindle-update.sh >/dev/null 2>&1

NAS_URL="http://192.168.1.100:8080"
# Kindle eips 預設以直向 Framebuffer (1264x1680) 繪製：
# 橫向擺放時，依實體翻頁鍵在左側或右側，將 ROTATE 設為 90 或 270
ROTATE="90"
TMP_PNG="/tmp/weather.png"

# 讀取 Kindle 電量百分比（若支援 gasgauge-info）
BATTERY=""
if command -v gasgauge-info >/dev/null 2>&1; then
    BAT_RAW=$(gasgauge-info -s 2>/dev/null | tr -dc '0-9')
    if [ -n "$BAT_RAW" ]; then
        BATTERY="&battery=${BAT_RAW}"
    fi
fi

URL="${NAS_URL}/weather.png?rotate=${ROTATE}${BATTERY}"

if curl -fsSL --max-time 20 -o "$TMP_PNG" "$URL"; then
    # 每隔數次或整點可先 eips -c 清除殘影；一般更新直接覆蓋繪製
    HOUR_MIN=$(date +%M)
    if [ "$HOUR_MIN" = "00" ]; then
        eips -c
    fi
    eips -g "$TMP_PNG"
fi
