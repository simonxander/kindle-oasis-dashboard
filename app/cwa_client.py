"""Client and parser for Taiwan Central Weather Administration (CWA) Open Data API."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx

from app.config import normalize_taiwan_location
from app.models import CommuterSlot, DailyForecast, HourlyForecast, WeatherDashboardData

logger = logging.getLogger(__name__)

CWA_BASE_URL = "https://opendata.cwa.gov.tw/api/v1/rest/datastore"
WEEKDAY_NAMES = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]

# Primary representative flatland stations per county/city to avoid mountain stations (e.g. 鞍部/玉山)
PREFERRED_COUNTY_STATIONS: dict[str, list[str]] = {
    "臺北市": ["臺北", "科教館", "信義", "松山"],
    "新北市": ["板橋", "新北", "三重", "永和", "新莊"],
    "桃園市": ["桃園", "中壢", "新屋", "八德"],
    "臺中市": ["臺中", "西屯", "文山"],
    "臺南市": ["臺南", "永康", "南區中心"],
    "高雄市": ["高雄", "楠梓", "鳳山", "左營"],
    "基隆市": ["基隆", "彭佳嶼"],
    "新竹市": ["新竹", "香山"],
    "新竹縣": ["竹北", "新竹", "湖口"],
    "苗栗縣": ["苗栗", "竹南", "頭份"],
    "彰化縣": ["彰化", "田中", "員林"],
    "南投縣": ["南投", "日月潭", "埔里"],
    "雲林縣": ["斗六", "虎尾", "麥寮"],
    "嘉義市": ["嘉義"],
    "嘉義縣": ["太保", "嘉義", "民雄"],
    "屏東縣": ["屏東", "潮州", "恆春"],
    "宜蘭縣": ["宜蘭", "羅東", "蘇澳"],
    "花蓮縣": ["花蓮", "吉安"],
    "臺東縣": ["臺東", "成功", "大武"],
    "澎湖縣": ["澎湖", "馬公"],
    "金門縣": ["金門"],
    "連江縣": ["馬祖"],
}


def _safe_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in {"-", "--", "X", "T", "-99", "-99.0"}:
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in {"-", "--", "X", "T", "-99", "-99.0"}:
        return None
    try:
        num = float(s)
        if num <= -50:
            return None
        return num
    except ValueError:
        return None


def _parse_dt(raw: str, tz: ZoneInfo) -> datetime:
    cleaned = raw.strip()
    if "T" in cleaned:
        dt = datetime.fromisoformat(cleaned)
    else:
        dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _extract_first_value(ev_list: Any, candidate_keys: tuple[str, ...]) -> Optional[str]:
    """Extract a scalar string from CWA ElementValue (supports both post-2024 named keys and legacy 'value')."""
    if isinstance(ev_list, dict):
        ev_list = [ev_list]
    if not isinstance(ev_list, list):
        return None
    for item in ev_list:
        if not isinstance(item, dict):
            continue
        for key in candidate_keys:
            if key in item and item[key] is not None:
                return str(item[key]).strip()
        if "value" in item and item["value"] is not None:
            return str(item["value"]).strip()
    for item in ev_list:
        if isinstance(item, dict):
            for k, v in item.items():
                if k.lower() not in {"measures", "measure"} and v is not None:
                    return str(v).strip()
    return None


def _find_fd0047_location(payload: dict[str, Any], location_name: str) -> Optional[dict[str, Any]]:
    records = payload.get("records") or {}
    locations_groups = (
        records.get("Locations")
        or records.get("locations")
        or (records.get("dataset", {}).get("locations"))
        or []
    )
    if isinstance(locations_groups, dict):
        locations_groups = [locations_groups]

    for grp in locations_groups:
        loc_list = grp.get("Location") or grp.get("location") or []
        for loc in loc_list:
            name = loc.get("LocationName") or loc.get("locationName") or ""
            if normalize_taiwan_location(name) == location_name:
                return loc
    return None


def _interpolate_point_series(points: list[tuple[datetime, float]], target: datetime) -> Optional[float]:
    """Return exact or linearly interpolated value at target datetime from sorted (dt, val) points."""
    if not points:
        return None
    if target <= points[0][0]:
        return points[0][1]
    if target >= points[-1][0]:
        return points[-1][1]
    for i in range(len(points) - 1):
        t1, v1 = points[i]
        t2, v2 = points[i + 1]
        if t1 <= target <= t2:
            span = (t2 - t1).total_seconds()
            if span <= 0:
                return v1
            ratio = (target - t1).total_seconds() / span
            return v1 + (v2 - v1) * ratio
    return points[-1][1]


def _lookup_interval(intervals: list[tuple[datetime, datetime, Any]], target: datetime) -> Any:
    """Find interval containing target datetime, or nearest interval if slightly out of bounds."""
    if not intervals:
        return None
    for st, et, val in intervals:
        if st <= target < et:
            return val
    # Nearest fallback
    nearest = min(
        intervals,
        key=lambda item: min(abs((target - item[0]).total_seconds()), abs((target - item[1]).total_seconds())),
    )
    return nearest[2]


def parse_fd0047_089_fine(
    payload: dict[str, Any],
    location_name: str,
    now: datetime,
    morning_hour: int = 8,
    noon_hour: int = 12,
    offwork_hour: int = 19,
    hourly_slots: int = 12,
) -> tuple[list[HourlyForecast], list[HourlyForecast], dict[date, dict[str, Any]], dict[str, Any]]:
    """
    Parse F-D0047-089 (3-day fine-grained forecast):
    Returns (hourly_12h, hourly_36h_pool, daily_agg_by_date, current_extras).
    Supports both 1-hour and 3-hour DataTime temperature points via seamless interpolation.
    """
    tz = now.tzinfo or ZoneInfo("Asia/Taipei")
    target_loc = _find_fd0047_location(payload, location_name)
    if not target_loc:
        return [], [], {}, {}

    elements = target_loc.get("WeatherElement") or target_loc.get("weatherElement") or []

    temp_points: list[tuple[datetime, float]] = []
    at_points: list[tuple[datetime, float]] = []
    rh_points: list[tuple[datetime, float]] = []
    ci_points: list[tuple[datetime, str]] = []
    pop_intervals: list[tuple[datetime, datetime, int]] = []
    wx_intervals: list[tuple[datetime, datetime, tuple[str, int]]] = []

    day_buckets: dict[date, dict[str, Any]] = defaultdict(
        lambda: {"temps": [], "pops": [], "rhs": [], "day_wx": None, "night_wx": None}
    )

    for el in elements:
        ename = (el.get("ElementName") or el.get("elementName") or "").strip()
        times = el.get("Time") or el.get("time") or []
        for t in times:
            dt_raw = t.get("DataTime") or t.get("dataTime")
            st_raw = t.get("StartTime") or t.get("startTime") or dt_raw
            et_raw = t.get("EndTime") or t.get("endTime")
            ev = t.get("ElementValue") or t.get("elementValue") or []

            if ename in {"溫度", "T", "平均溫度"} and st_raw:
                dt = _parse_dt(st_raw, tz)
                val = _safe_float(_extract_first_value(ev, ("Temperature", "value")))
                if val is not None:
                    temp_points.append((dt, val))
                    day_buckets[dt.date()]["temps"].append(round(val))

            elif ename in {"體感溫度", "AT"} and st_raw:
                dt = _parse_dt(st_raw, tz)
                val = _safe_float(_extract_first_value(ev, ("ApparentTemperature", "Temperature", "value")))
                if val is not None:
                    at_points.append((dt, val))

            elif ename in {"相對濕度", "RH", "平均相對濕度"} and st_raw:
                dt = _parse_dt(st_raw, tz)
                val = _safe_float(_extract_first_value(ev, ("RelativeHumidity", "value")))
                if val is not None:
                    rh_points.append((dt, val))
                    day_buckets[dt.date()]["rhs"].append(round(val))

            elif ename in {"舒適度指數", "CI", "舒適度"} and st_raw:
                dt = _parse_dt(st_raw, tz)
                desc = _extract_first_value(ev, ("ComfortIndexDescription", "ComfortIndex", "value"))
                # If first key is numeric index and second is description, prefer non-numeric description
                if isinstance(ev, list):
                    for item in ev:
                        if isinstance(item, dict) and "ComfortIndexDescription" in item:
                            desc = str(item["ComfortIndexDescription"]).strip()
                            break
                if desc and not desc.isdigit():
                    ci_points.append((dt, desc))

            elif ename in {"3小時降雨機率", "6小時降雨機率", "12小時降雨機率", "降雨機率", "PoP3h", "PoP6h", "PoP12h", "PoP"} and st_raw:
                st_dt = _parse_dt(st_raw, tz)
                et_dt = _parse_dt(et_raw, tz) if et_raw else (st_dt + timedelta(hours=3))
                pop_v = _safe_int(_extract_first_value(ev, ("ProbabilityOfPrecipitation", "value")))
                if pop_v is not None:
                    pop_intervals.append((st_dt, et_dt, pop_v))
                    day_buckets[st_dt.date()]["pops"].append(pop_v)

            elif ename in {"天氣現象", "Wx"} and st_raw:
                st_dt = _parse_dt(st_raw, tz)
                et_dt = _parse_dt(et_raw, tz) if et_raw else (st_dt + timedelta(hours=3))
                wx_text = _extract_first_value(ev, ("Weather", "value"))
                wx_code_str = _extract_first_value(ev, ("WeatherCode",))
                if wx_code_str is None and isinstance(ev, list) and len(ev) >= 2 and isinstance(ev[1], dict):
                    wx_code_str = str(ev[1].get("value") or "")
                wx_code = _safe_int(wx_code_str) or 4
                if wx_text:
                    wx_intervals.append((st_dt, et_dt, (wx_text, wx_code)))
                    is_night = st_dt.hour >= 18 or st_dt.hour < 6
                    if is_night:
                        if day_buckets[st_dt.date()]["night_wx"] is None:
                            day_buckets[st_dt.date()]["night_wx"] = (wx_text, wx_code)
                    else:
                        if day_buckets[st_dt.date()]["day_wx"] is None or st_dt.hour in {9, 12}:
                            day_buckets[st_dt.date()]["day_wx"] = (wx_text, wx_code)

    temp_points.sort(key=lambda x: x[0])
    at_points.sort(key=lambda x: x[0])
    rh_points.sort(key=lambda x: x[0])
    ci_points.sort(key=lambda x: x[0])
    pop_intervals.sort(key=lambda x: x[0])
    wx_intervals.sort(key=lambda x: x[0])

    # Start hourly strip from the nearest upcoming/current whole hour
    start_hour = (now + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    pool_36h: list[HourlyForecast] = []

    for offset in range(38):
        slot_dt = start_hour + timedelta(hours=offset)
        t_val = _interpolate_point_series(temp_points, slot_dt)
        if t_val is None:
            continue
        at_val = _interpolate_point_series(at_points, slot_dt)
        wx_pair = _lookup_interval(wx_intervals, slot_dt) or ("多雲", 4)
        pop_val = _lookup_interval(pop_intervals, slot_dt)
        is_night = slot_dt.hour >= 18 or slot_dt.hour < 6

        m_label = ""
        if slot_dt.hour == noon_hour:
            m_label = "中午"
        elif slot_dt.hour == offwork_hour:
            m_label = "下班"
        elif slot_dt.hour == morning_hour:
            m_label = "出門"

        pool_36h.append(
            HourlyForecast(
                time=slot_dt,
                temp=round(t_val),
                apparent_temp=round(at_val) if at_val is not None else None,
                weather_text=wx_pair[0],
                weather_code=wx_pair[1],
                pop=pop_val,
                is_night=is_night,
                is_milestone=slot_dt.hour in {noon_hour, offwork_hour},
                milestone_label=m_label,
            )
        )

    # Current extras at `now`
    now_wx = _lookup_interval(wx_intervals, now) or ("多雲", 4)
    now_pop = _lookup_interval(pop_intervals, now)
    now_t = _interpolate_point_series(temp_points, now)
    now_at = _interpolate_point_series(at_points, now)
    now_rh = _interpolate_point_series(rh_points, now)
    now_ci = ""
    if ci_points:
        nearest_ci = min(ci_points, key=lambda item: abs((now - item[0]).total_seconds()))
        now_ci = nearest_ci[1]

    extras = {
        "forecast_temp": round(now_t, 1) if now_t is not None else None,
        "apparent_temp": round(now_at) if now_at is not None else None,
        "humidity": round(now_rh) if now_rh is not None else None,
        "weather_text": now_wx[0],
        "weather_code": now_wx[1],
        "pop": now_pop,
        "comfort": now_ci,
    }

    return pool_36h[:hourly_slots], pool_36h, day_buckets, extras


def parse_fd0047_weekly(
    payload: dict[str, Any], location_name: str, now: datetime
) -> tuple[dict[date, DailyForecast], dict[str, Any]]:
    """Parse F-D0047-091 (1-week 12-hour county forecast) indexed by date."""
    tz = now.tzinfo or ZoneInfo("Asia/Taipei")
    target_loc = _find_fd0047_location(payload, location_name)
    if not target_loc:
        return {}, {}

    elements = target_loc.get("WeatherElement") or target_loc.get("weatherElement") or []
    day_buckets: dict[date, dict[str, Any]] = defaultdict(
        lambda: {
            "min_temps": [],
            "max_temps": [],
            "avg_temps": [],
            "pops": [],
            "rhs": [],
            "uvis": [],
            "winds": [],
            "day_wx": None,
            "night_wx": None,
        }
    )

    for el in elements:
        ename = (el.get("ElementName") or el.get("elementName") or "").strip()
        times = el.get("Time") or el.get("time") or []
        for t in times:
            st_raw = t.get("StartTime") or t.get("startTime") or t.get("DataTime") or t.get("dataTime")
            et_raw = t.get("EndTime") or t.get("endTime") or st_raw
            if not st_raw:
                continue
            st_dt = _parse_dt(st_raw, tz)
            et_dt = _parse_dt(et_raw, tz) if et_raw else st_dt
            slot_date = st_dt.date()
            is_night = st_dt.hour >= 18 or (st_dt.hour < 6 and (et_dt - st_dt) <= timedelta(hours=6))
            ev = t.get("ElementValue") or t.get("elementValue") or []
            bucket = day_buckets[slot_date]

            if ename in {"最高溫度", "MaxT"}:
                v = _safe_int(_extract_first_value(ev, ("MaxTemperature", "Temperature", "value")))
                if v is not None:
                    bucket["max_temps"].append(v)
            elif ename in {"最低溫度", "MinT"}:
                v = _safe_int(_extract_first_value(ev, ("MinTemperature", "Temperature", "value")))
                if v is not None:
                    bucket["min_temps"].append(v)
            elif ename in {"平均溫度", "T"}:
                v = _safe_int(_extract_first_value(ev, ("Temperature", "value")))
                if v is not None:
                    bucket["avg_temps"].append(v)
            elif ename in {"12小時降雨機率", "PoP12h", "PoP", "降雨機率"}:
                v = _safe_int(_extract_first_value(ev, ("ProbabilityOfPrecipitation", "value")))
                if v is not None:
                    bucket["pops"].append(v)
            elif ename in {"平均相對濕度", "RH"}:
                v = _safe_int(_extract_first_value(ev, ("RelativeHumidity", "value")))
                if v is not None:
                    bucket["rhs"].append(v)
            elif ename in {"紫外線指數", "UVI"}:
                v = _safe_int(_extract_first_value(ev, ("UVIndex", "value")))
                if v is not None:
                    bucket["uvis"].append(v)
            elif ename in {"最大風速", "風速", "WS"}:
                w = _extract_first_value(ev, ("BeaufortScale", "WindSpeed", "value"))
                if w:
                    bucket["winds"].append(w)
            elif ename in {"天氣現象", "Wx"}:
                wx_text = _extract_first_value(ev, ("Weather", "value"))
                wx_code_str = _extract_first_value(ev, ("WeatherCode",))
                if wx_code_str is None and isinstance(ev, list) and len(ev) >= 2 and isinstance(ev[1], dict):
                    wx_code_str = str(ev[1].get("value") or "")
                wx_code = _safe_int(wx_code_str) or 4
                if wx_text:
                    pair = (wx_text, wx_code)
                    if is_night:
                        if bucket["night_wx"] is None:
                            bucket["night_wx"] = pair
                    else:
                        bucket["day_wx"] = pair

    by_date: dict[date, DailyForecast] = {}
    today_extras: dict[str, Any] = {}

    for d in sorted(day_buckets.keys()):
        b = day_buckets[d]
        all_temps = b["min_temps"] + b["max_temps"] + b["avg_temps"]
        if not all_temps and not b["day_wx"] and not b["night_wx"]:
            continue
        min_t = min(b["min_temps"]) if b["min_temps"] else (min(all_temps) if all_temps else 20)
        max_t = max(b["max_temps"]) if b["max_temps"] else (max(all_temps) if all_temps else 25)
        if min_t > max_t:
            min_t, max_t = max_t, min_t

        primary_wx = b["day_wx"] or b["night_wx"] or ("多雲", 4)
        pop = max(b["pops"]) if b["pops"] else None
        rh = round(sum(b["rhs"]) / len(b["rhs"])) if b["rhs"] else None
        uvi = max(b["uvis"]) if b["uvis"] else None

        if d == now.date():
            today_extras = {
                "min_temp": min_t,
                "max_temp": max_t,
                "pop": pop,
                "humidity": rh,
                "uv_index": uvi,
                "wind_text": f"蒲氏 {b['winds'][0]} 級" if b["winds"] and b["winds"][0].isdigit() else (b["winds"][0] if b["winds"] else ""),
            }

        diff_days = (d - now.date()).days
        if diff_days == 0:
            w_label = "今日"
        elif diff_days == 1:
            w_label = "明日"
        elif diff_days == 2:
            w_label = "後天"
        else:
            w_label = WEEKDAY_NAMES[d.weekday()]

        by_date[d] = DailyForecast(
            target_date=d,
            weekday_label=w_label,
            sub_label=f"{d.strftime('%m/%d')} {WEEKDAY_NAMES[d.weekday()]}",
            weather_text=primary_wx[0],
            weather_code=primary_wx[1],
            min_temp=min_t,
            max_temp=max_t,
            pop=pop,
            humidity=rh,
        )

    return by_date, today_extras


def build_commuter_slots(
    hourly_pool: list[HourlyForecast],
    now: datetime,
    current_temp: Optional[float],
    morning_hour: int = 8,
    noon_hour: int = 12,
    offwork_hour: int = 19,
) -> list[CommuterSlot]:
    """Select the next 3 key commuter milestones (e.g. 中午 12:00 / 下班 19:00 / 晚間 22:00) from hourly pool."""
    if not hourly_pool:
        return []

    by_hour: dict[datetime, HourlyForecast] = {h.time: h for h in hourly_pool}
    late_hour = min(23, offwork_hour + 3) if offwork_hour < 21 else 23
    today = now.date()
    tomorrow = today + timedelta(days=1)
    tz = now.tzinfo or ZoneInfo("Asia/Taipei")

    candidates: list[tuple[datetime, str, str, bool]] = [
        (datetime(today.year, today.month, today.day, morning_hour, tzinfo=tz), f"出門 {morning_hour:02d}:00", "morning", False),
        (datetime(today.year, today.month, today.day, noon_hour, tzinfo=tz), f"中午 {noon_hour:02d}:00", "noon", False),
        (datetime(today.year, today.month, today.day, offwork_hour, tzinfo=tz), f"下班 {offwork_hour:02d}:00", "offwork", True),
    ]
    if late_hour != offwork_hour:
        candidates.append(
            (datetime(today.year, today.month, today.day, late_hour, tzinfo=tz), f"晚間 {late_hour:02d}:00", "night", False)
        )
    candidates.extend(
        [
            (datetime(tomorrow.year, tomorrow.month, tomorrow.day, morning_hour, tzinfo=tz), f"明早 {morning_hour:02d}:00", "morning", False),
            (datetime(tomorrow.year, tomorrow.month, tomorrow.day, noon_hour, tzinfo=tz), f"明午 {noon_hour:02d}:00", "noon", False),
            (datetime(tomorrow.year, tomorrow.month, tomorrow.day, offwork_hour, tzinfo=tz), f"明晚 {offwork_hour:02d}:00", "offwork", True),
        ]
    )

    cutoff = now - timedelta(minutes=25)
    selected: list[CommuterSlot] = []
    ref_temp = round(current_temp) if current_temp is not None else None

    for dt, title, tag, is_primary in candidates:
        if dt < cutoff:
            continue
        matched = by_hour.get(dt)
        if matched is None:
            # Find closest hour within 1h
            nearest = min(hourly_pool, key=lambda h: abs((h.time - dt).total_seconds()))
            if abs((nearest.time - dt).total_seconds()) <= 5400:
                matched = nearest
        if matched is None:
            continue
        diff = (matched.temp - ref_temp) if ref_temp is not None else None
        selected.append(
            CommuterSlot(
                title=title,
                tag=tag,
                time=dt,
                temp=matched.temp,
                apparent_temp=matched.apparent_temp,
                temp_diff_from_now=diff,
                weather_text=matched.weather_text,
                weather_code=matched.weather_code,
                pop=matched.pop,
                is_primary=is_primary,
                is_night=matched.is_night,
            )
        )
        if len(selected) >= 3:
            break

    return selected


def parse_oa0003_observation(
    payload: dict[str, Any], location_name: str, preferred_station: str = ""
) -> tuple[Optional[float], Optional[int], str]:
    """Parse O-A0003-001 (real-time weather station observation) selecting flatland/urban station."""
    records = payload.get("records") or {}
    stations = records.get("Station") or records.get("station") or records.get("location") or []
    if not stations:
        return None, None, ""

    candidates: list[tuple[int, float, dict[str, Any]]] = []
    preferred_names = [preferred_station.strip()] if preferred_station.strip() else PREFERRED_COUNTY_STATIONS.get(location_name, [])

    for st in stations:
        st_name = (st.get("StationName") or st.get("locationName") or "").strip()
        geo = st.get("GeoInfo") or {}
        county = normalize_taiwan_location(geo.get("CountyName") or "")
        if preferred_station.strip():
            if st_name != preferred_station.strip():
                continue
        elif county != location_name:
            continue

        weather_el = st.get("WeatherElement") or {}
        temp = _safe_float(weather_el.get("AirTemperature"))
        if temp is None:
            continue

        priority = preferred_names.index(st_name) if st_name in preferred_names else 999
        altitude = _safe_float(geo.get("StationAltitude"))
        alt_sort = altitude if altitude is not None else 500.0
        candidates.append((priority, alt_sort, st))

    if not candidates:
        return None, None, ""

    candidates.sort(key=lambda item: (item[0], item[1]))
    best = candidates[0][2]
    st_name = (best.get("StationName") or "").strip()
    weather_el = best.get("WeatherElement") or {}
    temp = _safe_float(weather_el.get("AirTemperature"))
    rh = _safe_int(weather_el.get("RelativeHumidity"))
    return temp, rh, st_name


class CWAWeatherClient:
    """Fetches and combines hourly 3-day forecast (F-D0047-089), weekly outlook (F-D0047-091), and live station temp."""

    def __init__(self, api_key: str, timezone: str = "Asia/Taipei", timeout: float = 15.0) -> None:
        self.api_key = api_key.strip()
        self.tz = ZoneInfo(timezone)
        self.timeout = timeout

    def fetch_dashboard_data(
        self,
        location_name: str = "臺北市",
        display_name: str = "",
        station_name: str = "",
        morning_hour: int = 8,
        noon_hour: int = 12,
        offwork_hour: int = 19,
        hourly_slots: int = 12,
    ) -> WeatherDashboardData:
        norm_loc = normalize_taiwan_location(location_name)
        shown_name = display_name.strip() or norm_loc
        now = datetime.now(self.tz)

        if not self.api_key:
            return build_demo_weather_data(
                location_name=norm_loc,
                display_name=shown_name,
                now=now,
                morning_hour=morning_hour,
                noon_hour=noon_hour,
                offwork_hour=offwork_hour,
                hourly_slots=hourly_slots,
                notice="尚未設定 CWA_API_KEY（範例資料）",
            )

        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            # 1. Fine-grained 3-day forecast (F-D0047-089) for 12-hour timeline & commuter cards
            resp_fine = client.get(
                f"{CWA_BASE_URL}/F-D0047-089",
                params={"Authorization": self.api_key, "LocationName": norm_loc, "format": "JSON"},
            )
            resp_fine.raise_for_status()
            hourly_12h, pool_36h, fine_days, fine_extras = parse_fd0047_089_fine(
                resp_fine.json(),
                norm_loc,
                now,
                morning_hour=morning_hour,
                noon_hour=noon_hour,
                offwork_hour=offwork_hour,
                hourly_slots=hourly_slots,
            )
            if not hourly_12h:
                resp_fine_all = client.get(
                    f"{CWA_BASE_URL}/F-D0047-089",
                    params={"Authorization": self.api_key, "format": "JSON"},
                )
                resp_fine_all.raise_for_status()
                hourly_12h, pool_36h, fine_days, fine_extras = parse_fd0047_089_fine(
                    resp_fine_all.json(),
                    norm_loc,
                    now,
                    morning_hour=morning_hour,
                    noon_hour=noon_hour,
                    offwork_hour=offwork_hour,
                    hourly_slots=hourly_slots,
                )

            # 2. Weekly forecast (F-D0047-091) for complete 3-day min/max & UV index
            resp_week = client.get(
                f"{CWA_BASE_URL}/F-D0047-091",
                params={"Authorization": self.api_key, "LocationName": norm_loc, "format": "JSON"},
            )
            resp_week.raise_for_status()
            weekly_by_date, week_today_extras = parse_fd0047_weekly(resp_week.json(), norm_loc, now)
            if not weekly_by_date:
                resp_week_all = client.get(
                    f"{CWA_BASE_URL}/F-D0047-091",
                    params={"Authorization": self.api_key, "format": "JSON"},
                )
                resp_week_all.raise_for_status()
                weekly_by_date, week_today_extras = parse_fd0047_weekly(resp_week_all.json(), norm_loc, now)

            # 3. Current station observation (O-A0003-001) - best effort
            obs_temp: Optional[float] = None
            obs_rh: Optional[int] = None
            obs_station = ""
            try:
                resp_obs = client.get(
                    f"{CWA_BASE_URL}/O-A0003-001",
                    params={"Authorization": self.api_key, "format": "JSON"},
                )
                if resp_obs.status_code == 200:
                    obs_temp, obs_rh, obs_station = parse_oa0003_observation(
                        resp_obs.json(), norm_loc, preferred_station=station_name
                    )
            except Exception as exc:
                logger.warning("Optional O-A0003-001 observation fetch failed: %s", exc)

        current_temp = obs_temp if obs_temp is not None else fine_extras.get("forecast_temp")

        # Today min/max combining today's hourly points + F-D0047-091 today
        today_hourly_temps = fine_days.get(now.date(), {}).get("temps", [])
        if current_temp is not None:
            today_hourly_temps = list(today_hourly_temps) + [round(current_temp)]
        w_min = week_today_extras.get("min_temp")
        w_max = week_today_extras.get("max_temp")
        min_candidates = [x for x in ([min(today_hourly_temps)] if today_hourly_temps else []) + [w_min] if x is not None]
        max_candidates = [x for x in ([max(today_hourly_temps)] if today_hourly_temps else []) + [w_max] if x is not None]
        today_min = min(min_candidates) if min_candidates else 18
        today_max = max(max_candidates) if max_candidates else 24

        # Next 3 days (Tomorrow, Day+2, Day+3)
        next_days: list[DailyForecast] = []
        for offset in (1, 2, 3):
            target_d = now.date() + timedelta(days=offset)
            if target_d in weekly_by_date:
                next_days.append(weekly_by_date[target_d])
            elif target_d in fine_days:
                fb = fine_days[target_d]
                temps = fb["temps"] or [18, 23]
                wx = fb["day_wx"] or fb["night_wx"] or ("多雲", 4)
                w_label = "明日" if offset == 1 else ("後天" if offset == 2 else WEEKDAY_NAMES[target_d.weekday()])
                next_days.append(
                    DailyForecast(
                        target_date=target_d,
                        weekday_label=w_label,
                        sub_label=f"{target_d.strftime('%m/%d')} {WEEKDAY_NAMES[target_d.weekday()]}",
                        weather_text=wx[0],
                        weather_code=wx[1],
                        min_temp=min(temps),
                        max_temp=max(temps),
                        pop=max(fb["pops"]) if fb["pops"] else None,
                    )
                )

        commuter_slots = build_commuter_slots(
            pool_36h,
            now=now,
            current_temp=current_temp,
            morning_hour=morning_hour,
            noon_hour=noon_hour,
            offwork_hour=offwork_hour,
        )

        today_pop = fine_extras.get("pop")
        if today_pop is None:
            today_pop = week_today_extras.get("pop")

        return WeatherDashboardData(
            location_name=norm_loc,
            display_name=shown_name,
            updated_at=now,
            current_temp=current_temp,
            apparent_temp=fine_extras.get("apparent_temp"),
            today_min_temp=today_min,
            today_max_temp=today_max,
            today_weather_text=fine_extras.get("weather_text") or "多雲",
            today_weather_code=fine_extras.get("weather_code") or 4,
            today_pop=today_pop,
            today_comfort=fine_extras.get("comfort") or "",
            humidity=obs_rh if obs_rh is not None else (fine_extras.get("humidity") or week_today_extras.get("humidity")),
            uv_index=week_today_extras.get("uv_index"),
            wind_text=week_today_extras.get("wind_text", ""),
            station_name=obs_station,
            is_night=now.hour >= 18 or now.hour < 6,
            commuter_slots=commuter_slots,
            hourly=hourly_12h,
            next_days=next_days,
            is_demo=False,
        )


def build_demo_weather_data(
    location_name: str = "臺北市",
    display_name: str = "臺北市",
    now: Optional[datetime] = None,
    morning_hour: int = 8,
    noon_hour: int = 12,
    offwork_hour: int = 19,
    hourly_slots: int = 12,
    notice: str = "",
) -> WeatherDashboardData:
    """Realistic sample commuter weather data for previewing and automated tests."""
    tz = ZoneInfo("Asia/Taipei")
    ref = now or datetime.now(tz)
    start_hour = (ref + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)

    # Diurnal temperature curve peaking around 13:00-14:00 (25°C) and cooling to 18°C by evening with evening shower
    def _demo_hour_profile(dt: datetime) -> tuple[int, int, str, int, int]:
        h = dt.hour
        curve = {
            0: (17, 16, "陰短暫雨", 11, 40),
            1: (17, 16, "多雲", 4, 30),
            2: (16, 15, "多雲", 4, 20),
            3: (16, 15, "多雲", 4, 20),
            4: (16, 15, "多雲", 4, 20),
            5: (17, 16, "多雲時晴", 3, 10),
            6: (18, 17, "多雲時晴", 3, 10),
            7: (19, 19, "晴時多雲", 2, 10),
            8: (20, 20, "晴時多雲", 2, 10),
            9: (21, 21, "晴時多雲", 2, 10),
            10: (22, 22, "多雲時晴", 3, 10),
            11: (23, 24, "多雲時晴", 3, 10),
            12: (24, 25, "多雲時晴", 3, 10),
            13: (25, 26, "晴時多雲", 2, 10),
            14: (25, 25, "多雲", 4, 20),
            15: (24, 24, "多雲", 4, 20),
            16: (22, 22, "多雲時陰", 5, 30),
            17: (21, 20, "陰短暫雨", 11, 50),
            18: (20, 19, "陰短暫雨", 11, 60),
            19: (19, 17, "陰短暫雨", 11, 60),
            20: (18, 17, "多雲短暫雨", 8, 50),
            21: (18, 17, "多雲短暫雨", 8, 40),
            22: (17, 16, "多雲", 4, 30),
            23: (17, 16, "多雲", 4, 20),
        }
        return curve[h]

    pool_36h: list[HourlyForecast] = []
    for offset in range(36):
        slot_dt = start_hour + timedelta(hours=offset)
        t_val, at_val, wx_txt, wx_code, pop = _demo_hour_profile(slot_dt)
        m_label = "中午" if slot_dt.hour == noon_hour else ("下班" if slot_dt.hour == offwork_hour else ("出門" if slot_dt.hour == morning_hour else ""))
        pool_36h.append(
            HourlyForecast(
                time=slot_dt,
                temp=t_val,
                apparent_temp=at_val,
                weather_text=wx_txt,
                weather_code=wx_code,
                pop=pop,
                is_night=slot_dt.hour >= 18 or slot_dt.hour < 6,
                is_milestone=slot_dt.hour in {noon_hour, offwork_hour},
                milestone_label=m_label,
            )
        )

    current_temp = 22.4
    commuter_slots = build_commuter_slots(
        pool_36h,
        now=ref,
        current_temp=current_temp,
        morning_hour=morning_hour,
        noon_hour=noon_hour,
        offwork_hour=offwork_hour,
    )

    sample_3days = [
        ("明日", 1, "陰時多雲短暫雨", 11, 16, 21, 60),
        ("後天", 2, "多雲時晴", 3, 15, 22, 20),
        ("", 3, "晴時多雲", 2, 17, 25, 10),
    ]
    next_days: list[DailyForecast] = []
    for lbl, offset, wx_txt, wx_code, t_min, t_max, pop in sample_3days:
        d = ref.date() + timedelta(days=offset)
        w_label = lbl or WEEKDAY_NAMES[d.weekday()]
        next_days.append(
            DailyForecast(
                target_date=d,
                weekday_label=w_label,
                sub_label=f"{d.strftime('%m/%d')} {WEEKDAY_NAMES[d.weekday()]}",
                weather_text=wx_txt,
                weather_code=wx_code,
                min_temp=t_min,
                max_temp=t_max,
                pop=pop,
            )
        )

    return WeatherDashboardData(
        location_name=location_name,
        display_name=display_name or location_name,
        updated_at=ref,
        current_temp=current_temp,
        apparent_temp=23,
        today_min_temp=17,
        today_max_temp=25,
        today_weather_text="多雲時晴",
        today_weather_code=3,
        today_pop=20,
        today_comfort="舒適，傍晚轉涼有雨",
        humidity=68,
        uv_index=5,
        wind_text="蒲氏 2 級",
        station_name="臺北",
        is_night=ref.hour >= 18 or ref.hour < 6,
        commuter_slots=commuter_slots,
        hourly=pool_36h[:hourly_slots],
        next_days=next_days,
        is_demo=True,
        notice=notice,
    )
