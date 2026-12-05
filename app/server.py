"""HTTP server exposing /weather.png, fullscreen Kindle HTML viewer, and health endpoints."""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from dataclasses import replace
from typing import Optional

from fastapi import FastAPI, Query, Response
from fastapi.responses import HTMLResponse, JSONResponse

from app.config import Settings, normalize_taiwan_location
from app.cwa_client import CWAWeatherClient, build_demo_weather_data
from app.models import WeatherDashboardData
from app.renderer import render_dashboard_png

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class WeatherCache:
    """Thread-safe TTL cache with stale-on-error fallback for 24/7 NAS reliability."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = CWAWeatherClient(
            api_key=settings.cwa_api_key,
            timezone=settings.timezone,
        )
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str, str, int, int], tuple[float, WeatherDashboardData]] = {}

    def get_weather(
        self,
        location_name: str,
        display_name: str,
        station_name: str,
        noon_hour: Optional[int] = None,
        offwork_hour: Optional[int] = None,
        force_refresh: bool = False,
        demo: bool = False,
    ) -> WeatherDashboardData:
        norm_loc = normalize_taiwan_location(location_name or self.settings.location_name)
        shown_name = display_name.strip() or (
            self.settings.display_name if norm_loc == self.settings.location_name else norm_loc
        )
        st_name = station_name.strip() or (
            self.settings.station_name if norm_loc == self.settings.location_name else ""
        )
        n_hr = self.settings.noon_hour if noon_hour is None else noon_hour
        off_hr = self.settings.offwork_hour if offwork_hour is None else offwork_hour

        if demo:
            return build_demo_weather_data(
                location_name=norm_loc,
                display_name=shown_name,
                morning_hour=self.settings.morning_hour,
                noon_hour=n_hr,
                offwork_hour=off_hr,
                hourly_slots=self.settings.hourly_slots,
            )

        key = (norm_loc, shown_name, st_name, n_hr, off_hr)
        now_mono = time.monotonic()

        with self._lock:
            cached = self._entries.get(key)
            if cached and not force_refresh:
                fetched_at, data = cached
                if now_mono - fetched_at < self.settings.cache_ttl_seconds:
                    return data

        try:
            fresh = self.client.fetch_dashboard_data(
                location_name=norm_loc,
                display_name=shown_name,
                station_name=st_name,
                morning_hour=self.settings.morning_hour,
                noon_hour=n_hr,
                offwork_hour=off_hr,
                hourly_slots=self.settings.hourly_slots,
            )
            with self._lock:
                self._entries[key] = (time.monotonic(), fresh)
            return fresh
        except Exception as exc:
            logger.error("Failed to fetch weather from CWA: %s", exc)
            with self._lock:
                stale = self._entries.get(key)
            if stale:
                logger.warning("Serving stale cached weather data for %s", norm_loc)
                return replace(stale[1], notice="網路連線異常（顯示快取資料）")
            return build_demo_weather_data(
                location_name=norm_loc,
                display_name=shown_name,
                morning_hour=self.settings.morning_hour,
                noon_hour=n_hr,
                offwork_hour=off_hr,
                hourly_slots=self.settings.hourly_slots,
                notice="氣象署連線失敗（暫時顯示範例資料）",
            )


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    cache = WeatherCache(cfg)

    app = FastAPI(
        title="Kindle Oasis Weather Dashboard",
        description="Generates 8-bit grayscale E-Ink weather PNGs (12h Hourly + Commuter Focus + 3-Day Outlook) for Kindle Oasis.",
        version="1.1.0",
    )
    app.state.settings = cfg
    app.state.cache = cache

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "location": cfg.location_name,
                "resolution": f"{cfg.width}x{cfg.height}",
                "rotate": cfg.rotate,
                "noon_hour": cfg.noon_hour,
                "offwork_hour": cfg.offwork_hour,
                "api_key_configured": bool(cfg.cwa_api_key),
            }
        )

    @app.get("/api/weather")
    def api_weather(
        location: Optional[str] = Query(default=None, description="臺灣縣市名稱，如：臺北市"),
        display_name: Optional[str] = Query(default=None, description="自訂顯示標題"),
        noon_hour: Optional[int] = Query(default=None, ge=0, le=23, description="中午重點時段（0-23）"),
        offwork_hour: Optional[int] = Query(default=None, ge=0, le=23, description="下班重點時段（0-23）"),
        demo: bool = Query(default=False, description="強制回傳範例天氣資料"),
        refresh: bool = Query(default=False, description="略過快取重新抓取"),
    ) -> JSONResponse:
        data = cache.get_weather(
            location_name=location or cfg.location_name,
            display_name=display_name or "",
            station_name=cfg.station_name,
            noon_hour=noon_hour,
            offwork_hour=offwork_hour,
            force_refresh=refresh,
            demo=demo,
        )
        raw = dataclasses.asdict(data)
        return JSONResponse(
            content=_serialize_dates(raw),
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/weather.png")
    def weather_png(
        location: Optional[str] = Query(default=None, description="臺灣縣市名稱，如：臺北市、新北市、臺中市"),
        display_name: Optional[str] = Query(default=None, description="畫面左上角自訂顯示地名"),
        noon_hour: Optional[int] = Query(default=None, ge=0, le=23, description="中午時段小時（預設 12）"),
        offwork_hour: Optional[int] = Query(default=None, ge=0, le=23, description="下班時段小時（預設 19）"),
        width: Optional[int] = Query(default=None, ge=320, le=3840),
        height: Optional[int] = Query(default=None, ge=320, le=3840),
        rotate: Optional[int] = Query(default=None, description="旋轉角度：0, 90, 180, 270（供越獄 eips 直向緩衝區使用）"),
        battery: Optional[int] = Query(default=None, alias="battery", ge=0, le=100, description="Kindle 電量百分比 (0-100)"),
        bat: Optional[int] = Query(default=None, ge=0, le=100, description="Kindle 電量百分比簡寫參數"),
        invert: Optional[bool] = Query(default=None, description="深色反轉模式"),
        demo: bool = Query(default=False, description="使用內建範例資料繪製"),
        refresh: bool = Query(default=False, description="強制更新氣象快取"),
    ) -> Response:
        data = cache.get_weather(
            location_name=location or cfg.location_name,
            display_name=display_name or "",
            station_name=cfg.station_name,
            noon_hour=noon_hour,
            offwork_hour=offwork_hour,
            force_refresh=refresh,
            demo=demo,
        )
        bat_level = battery if battery is not None else bat
        rot = cfg.rotate if rotate is None else (rotate % 360 if rotate % 360 in {0, 90, 180, 270} else 0)
        png_bytes = render_dashboard_png(
            data=data,
            width=width or cfg.width,
            height=height or cfg.height,
            rotate=rot,
            invert=cfg.invert if invert is None else invert,
            battery_percent=bat_level,
            font_regular_path=cfg.font_regular_path,
            font_bold_path=cfg.font_bold_path,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
            },
        )

    @app.get("/", response_class=HTMLResponse)
    def index_viewer() -> HTMLResponse:
        """Fullscreen E-Ink friendly HTML page compatible with Kindle Experimental Browser & desktop preview."""
        refresh_ms = max(60, cfg.cache_ttl_seconds) * 1000
        html = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>Kindle Oasis 天氣看板 - {cfg.display_name}</title>
  <style>
    html, body {{
      margin: 0;
      padding: 0;
      width: 100%;
      height: 100%;
      background: #ffffff;
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    img#dashboard {{
      max-width: 100vw;
      max-height: 100vh;
      width: auto;
      height: auto;
      display: block;
      object-fit: contain;
    }}
  </style>
</head>
<body>
  <img id="dashboard" src="/weather.png" alt="Weather Dashboard">
  <script>
    (function () {{
      var img = document.getElementById('dashboard');
      var query = window.location.search || '';
      function reloadImage() {{
        var sep = query ? '&' : '?';
        img.src = '/weather.png' + query + sep + '_t=' + new Date().getTime();
      }}
      if (query) {{
        reloadImage();
      }}
      setInterval(reloadImage, {refresh_ms});
    }})();
  </script>
</body>
</html>"""
        return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

    return app


def _serialize_dates(obj: object) -> object:
    if isinstance(obj, dict):
        return {k: _serialize_dates(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize_dates(x) for x in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


app = create_app()

if __name__ == "__main__":
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("app.server:app", host="0.0.0.0", port=settings.port, log_level="info")
