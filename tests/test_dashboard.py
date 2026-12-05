"""Unit and integration tests for CWA hourly/3-day parsing, Kindle PNG specs, and HTTP endpoints."""

from __future__ import annotations

import io
import struct
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings, normalize_taiwan_location
from app.cwa_client import (
    build_commuter_slots,
    build_demo_weather_data,
    parse_fd0047_089_fine,
    parse_fd0047_weekly,
    parse_oa0003_observation,
)
from app.renderer import render_dashboard_png
from app.server import create_app


def _inspect_png_ihdr(png_bytes: bytes) -> tuple[int, int, int, int, int]:
    """Return (width, height, bit_depth, color_type, interlace_method) from raw PNG IHDR chunk."""
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    chunk_len, chunk_type = struct.unpack(">I4s", png_bytes[8:16])
    assert chunk_type == b"IHDR"
    assert chunk_len == 13
    width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
        ">IIBBBBB", png_bytes[16:29]
    )
    return width, height, bit_depth, color_type, interlace


def test_normalize_taiwan_location() -> None:
    assert normalize_taiwan_location("台北市") == "臺北市"
    assert normalize_taiwan_location("台中市") == "臺中市"
    assert normalize_taiwan_location(" 新北市 ") == "新北市"


def test_parse_fd0047_089_hourly_and_commuter_slots() -> None:
    tz = ZoneInfo("Asia/Taipei")
    now = datetime(2026, 12, 5, 10, 40, tzinfo=tz)
    sample = {
        "records": {
            "Locations": [
                {
                    "Location": [
                        {
                            "LocationName": "臺北市",
                            "WeatherElement": [
                                {
                                    "ElementName": "溫度",
                                    "Time": [
                                        {"DataTime": "2026-12-05T09:00:00+08:00", "ElementValue": [{"Temperature": "21"}]},
                                        {"DataTime": "2026-12-05T12:00:00+08:00", "ElementValue": [{"Temperature": "24"}]},
                                        {"DataTime": "2026-12-05T15:00:00+08:00", "ElementValue": [{"Temperature": "23"}]},
                                        {"DataTime": "2026-12-05T18:00:00+08:00", "ElementValue": [{"Temperature": "20"}]},
                                        {"DataTime": "2026-12-05T21:00:00+08:00", "ElementValue": [{"Temperature": "17"}]},
                                        {"DataTime": "2026-12-06T00:00:00+08:00", "ElementValue": [{"Temperature": "16"}]},
                                    ],
                                },
                                {
                                    "ElementName": "3小時降雨機率",
                                    "Time": [
                                        {
                                            "StartTime": "2026-12-05T09:00:00+08:00",
                                            "EndTime": "2026-12-05T15:00:00+08:00",
                                            "ElementValue": [{"ProbabilityOfPrecipitation": "10"}],
                                        },
                                        {
                                            "StartTime": "2026-12-05T15:00:00+08:00",
                                            "EndTime": "2026-12-06T00:00:00+08:00",
                                            "ElementValue": [{"ProbabilityOfPrecipitation": "60"}],
                                        },
                                    ],
                                },
                                {
                                    "ElementName": "天氣現象",
                                    "Time": [
                                        {
                                            "StartTime": "2026-12-05T09:00:00+08:00",
                                            "EndTime": "2026-12-05T15:00:00+08:00",
                                            "ElementValue": [{"Weather": "多雲時晴", "WeatherCode": "03"}],
                                        },
                                        {
                                            "StartTime": "2026-12-05T15:00:00+08:00",
                                            "EndTime": "2026-12-06T00:00:00+08:00",
                                            "ElementValue": [{"Weather": "陰短暫雨", "WeatherCode": "11"}],
                                        },
                                    ],
                                },
                            ],
                        }
                    ]
                }
            ]
        }
    }
    hourly_12h, pool_36h, _, _ = parse_fd0047_089_fine(
        sample, "臺北市", now, morning_hour=8, noon_hour=12, offwork_hour=19, hourly_slots=12
    )
    assert len(hourly_12h) == 12
    # Starts at 11:00 since now is 10:40
    assert hourly_12h[0].time.hour == 11
    assert hourly_12h[1].time.hour == 12
    assert hourly_12h[1].temp == 24
    assert hourly_12h[1].is_milestone is True
    assert hourly_12h[1].milestone_label == "中午"

    # Check 19:00 interpolated between 18:00 (20°C) and 21:00 (17°C) -> 19°C, PoP 60%
    h19 = [h for h in hourly_12h if h.time.hour == 19][0]
    assert h19.temp == 19
    assert h19.pop == 60
    assert h19.is_milestone is True
    assert h19.milestone_label == "下班"

    slots = build_commuter_slots(pool_36h, now=now, current_temp=22.0, noon_hour=12, offwork_hour=19)
    assert len(slots) == 3
    assert slots[0].title == "中午 12:00"
    assert slots[0].temp_diff_from_now == 2
    assert slots[1].title == "下班 19:00"
    assert slots[1].is_primary is True
    assert slots[1].temp_diff_from_now == -3


def test_parse_fd0047_weekly_by_date() -> None:
    tz = ZoneInfo("Asia/Taipei")
    now = datetime(2026, 12, 5, 10, 0, tzinfo=tz)
    sample = {
        "records": {
            "Locations": [
                {
                    "Location": [
                        {
                            "LocationName": "臺北市",
                            "WeatherElement": [
                                {
                                    "ElementName": "最高溫度",
                                    "Time": [
                                        {
                                            "StartTime": "2026-12-06T06:00:00+08:00",
                                            "EndTime": "2026-12-06T18:00:00+08:00",
                                            "ElementValue": [{"MaxTemperature": "21"}],
                                        }
                                    ],
                                },
                                {
                                    "ElementName": "最低溫度",
                                    "Time": [
                                        {
                                            "StartTime": "2026-12-06T06:00:00+08:00",
                                            "EndTime": "2026-12-06T18:00:00+08:00",
                                            "ElementValue": [{"MinTemperature": "15"}],
                                        }
                                    ],
                                },
                                {
                                    "ElementName": "天氣現象",
                                    "Time": [
                                        {
                                            "StartTime": "2026-12-06T06:00:00+08:00",
                                            "EndTime": "2026-12-06T18:00:00+08:00",
                                            "ElementValue": [{"Weather": "陰有雨", "WeatherCode": "14"}],
                                        }
                                    ],
                                },
                            ],
                        }
                    ]
                }
            ]
        }
    }
    by_date, _ = parse_fd0047_weekly(sample, "臺北市", now)
    d_tom = now.date().replace(day=6)
    assert d_tom in by_date
    assert by_date[d_tom].weekday_label == "明日"
    assert by_date[d_tom].max_temp == 21
    assert by_date[d_tom].min_temp == 15


def test_parse_oa0003_avoids_mountain_station() -> None:
    payload = {
        "records": {
            "Station": [
                {
                    "StationName": "鞍部",
                    "GeoInfo": {"CountyName": "臺北市", "StationAltitude": "837.6"},
                    "WeatherElement": {"AirTemperature": "12.3", "RelativeHumidity": "96"},
                },
                {
                    "StationName": "臺北",
                    "GeoInfo": {"CountyName": "臺北市", "StationAltitude": "6.3"},
                    "WeatherElement": {"AirTemperature": "22.5", "RelativeHumidity": "68"},
                },
            ]
        }
    }
    temp, rh, station = parse_oa0003_observation(payload, "臺北市")
    assert station == "臺北"
    assert temp == 22.5
    assert rh == 68


def test_kindle_png_binary_format_and_rotation() -> None:
    demo = build_demo_weather_data()
    assert len(demo.hourly) == 12
    assert len(demo.next_days) == 3

    png_landscape = render_dashboard_png(demo, width=1680, height=1264, rotate=0, battery_percent=84)
    w, h, bit_depth, color_type, interlace = _inspect_png_ihdr(png_landscape)
    assert (w, h) == (1680, 1264)
    assert bit_depth == 8
    assert color_type == 0
    assert interlace == 0

    img = Image.open(io.BytesIO(png_landscape))
    assert img.mode == "L"

    png_rotated = render_dashboard_png(demo, width=1680, height=1264, rotate=90)
    rw, rh, _, r_color_type, r_interlace = _inspect_png_ihdr(png_rotated)
    assert (rw, rh) == (1264, 1680)
    assert r_color_type == 0
    assert r_interlace == 0


def test_http_endpoints() -> None:
    cfg = Settings(
        cwa_api_key="",
        location_name="臺北市",
        display_name="臺北市",
        station_name="",
        width=1680,
        height=1264,
        rotate=0,
        cache_ttl_seconds=900,
        timezone="Asia/Taipei",
        port=8080,
        invert=False,
        morning_hour=8,
        noon_hour=12,
        offwork_hour=19,
        hourly_slots=12,
        font_regular_path="",
        font_bold_path="",
    )
    client = TestClient(create_app(cfg))

    r_health = client.get("/healthz")
    assert r_health.status_code == 200
    assert r_health.json()["offwork_hour"] == 19

    r_png = client.get("/weather.png?demo=1&battery=90&offwork_hour=19")
    assert r_png.status_code == 200
    assert r_png.headers["content-type"] == "image/png"
    w, h, bit_depth, color_type, interlace = _inspect_png_ihdr(r_png.content)
    assert (w, h, bit_depth, color_type, interlace) == (1680, 1264, 8, 0, 0)
