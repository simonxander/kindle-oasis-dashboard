"""Weather data models for rendering the Kindle E-Ink commuter dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional


@dataclass(frozen=True)
class HourlyForecast:
    """Single-hour forecast point for the 12-hour timeline and commuter cards."""

    time: datetime
    temp: int
    apparent_temp: Optional[int]
    weather_text: str
    weather_code: int
    pop: Optional[int] = None
    is_night: bool = False
    is_milestone: bool = False
    milestone_label: str = ""  # e.g. "中午", "下班"


@dataclass(frozen=True)
class CommuterSlot:
    """Highlighted key moment card (e.g. 中午 12:00 / 下班 19:00 / 晚間 22:00)."""

    title: str  # e.g. "中午 12:00", "下班 19:00"
    tag: str  # e.g. "noon", "offwork", "night", "morning"
    time: datetime
    temp: int
    apparent_temp: Optional[int]
    temp_diff_from_now: Optional[int]
    weather_text: str
    weather_code: int
    pop: Optional[int] = None
    is_primary: bool = False  # Highlighted card (e.g. 下班時段)
    is_night: bool = False


@dataclass(frozen=True)
class DailyForecast:
    """Single-day forecast for the 3-day outlook strip."""

    target_date: date
    weekday_label: str  # e.g. "明日", "週一", "週二"
    sub_label: str  # e.g. "12/06 週日"
    weather_text: str
    weather_code: int
    min_temp: int
    max_temp: int
    pop: Optional[int] = None
    humidity: Optional[int] = None


@dataclass(frozen=True)
class WeatherDashboardData:
    """Complete weather payload required to draw a single commuter dashboard frame."""

    location_name: str
    display_name: str
    updated_at: datetime
    current_temp: Optional[float]
    apparent_temp: Optional[int]
    today_min_temp: int
    today_max_temp: int
    today_weather_text: str
    today_weather_code: int
    today_pop: Optional[int]
    today_comfort: str
    humidity: Optional[int] = None
    uv_index: Optional[int] = None
    wind_text: str = ""
    station_name: str = ""
    is_night: bool = False
    commuter_slots: list[CommuterSlot] = field(default_factory=list)
    hourly: list[HourlyForecast] = field(default_factory=list)
    next_days: list[DailyForecast] = field(default_factory=list)
    is_demo: bool = False
    notice: str = ""
