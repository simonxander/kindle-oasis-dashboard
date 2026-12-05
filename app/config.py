"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    val = os.getenv(name)
    if val is None or not val.strip():
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def _parse_hour(raw: str, default: int) -> int:
    """Parse hour from '19', '19:00', or '19:30' (rounds to hour 0..23)."""
    s = raw.strip()
    if not s:
        return default
    if ":" in s:
        parts = s.split(":", 1)
        try:
            h = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 else 0
            if m >= 30:
                h = (h + 1) % 24
            return max(0, min(23, h))
        except ValueError:
            return default
    try:
        return max(0, min(23, int(s)))
    except ValueError:
        return default


def normalize_taiwan_location(name: str) -> str:
    """Normalize '台' to '臺' for CWA Open Data API queries."""
    cleaned = name.strip()
    if cleaned.startswith("台"):
        return "臺" + cleaned[1:]
    return cleaned.replace("台北", "臺北").replace("台中", "臺中").replace("台南", "臺南").replace("台東", "臺東")


@dataclass(frozen=True)
class Settings:
    cwa_api_key: str
    location_name: str
    display_name: str
    station_name: str
    width: int
    height: int
    rotate: int
    cache_ttl_seconds: int
    timezone: str
    port: int
    invert: bool
    morning_hour: int
    noon_hour: int
    offwork_hour: int
    hourly_slots: int
    font_regular_path: str
    font_bold_path: str

    @classmethod
    def from_env(cls) -> "Settings":
        raw_loc = os.getenv("LOCATION_NAME", "臺北市").strip() or "臺北市"
        norm_loc = normalize_taiwan_location(raw_loc)
        display = os.getenv("DISPLAY_NAME", "").strip() or norm_loc
        rotate = _env_int("ROTATE", 0) % 360
        if rotate not in {0, 90, 180, 270}:
            rotate = 0

        return cls(
            cwa_api_key=os.getenv("CWA_API_KEY", "").strip(),
            location_name=norm_loc,
            display_name=display,
            station_name=os.getenv("STATION_NAME", "").strip(),
            width=_env_int("WIDTH", 1680),
            height=_env_int("HEIGHT", 1264),
            rotate=rotate,
            cache_ttl_seconds=max(60, _env_int("CACHE_TTL_SECONDS", 900)),
            timezone=os.getenv("TZ", "Asia/Taipei").strip() or "Asia/Taipei",
            port=_env_int("PORT", 8080),
            invert=_env_bool("DARK_MODE", False),
            morning_hour=_parse_hour(os.getenv("MORNING_HOUR", "8"), 8),
            noon_hour=_parse_hour(os.getenv("NOON_HOUR", "12"), 12),
            offwork_hour=_parse_hour(os.getenv("OFFWORK_HOUR", "19"), 19),
            hourly_slots=max(6, min(16, _env_int("HOURLY_SLOTS", 12))),
            font_regular_path=os.getenv("FONT_REGULAR_PATH", "").strip(),
            font_bold_path=os.getenv("FONT_BOLD_PATH", "").strip(),
        )
