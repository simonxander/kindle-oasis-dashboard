"""E-Ink optimized grayscale PNG renderer for Kindle Oasis (Commuter 12h Hourly + 3-Day Layout)."""

from __future__ import annotations

import io
import os
from functools import lru_cache
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.icons import draw_battery_glyph, draw_raindrop_glyph, draw_weather_icon
from app.models import WeatherDashboardData

FULL_WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

REGULAR_FONT_CANDIDATES: list[tuple[str, int]] = [
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 3),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 3),
    ("/System/Library/Fonts/PingFang.ttc", 2),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
]

BOLD_FONT_CANDIDATES: list[tuple[str, int]] = [
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 3),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 3),
    ("/System/Library/Fonts/PingFang.ttc", 1),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
]


@lru_cache(maxsize=64)
def _load_font(
    size: int,
    bold: bool = False,
    custom_regular: str = "",
    custom_bold: str = "",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    custom = custom_bold if bold and custom_bold else (custom_regular if not bold and custom_regular else "")
    if custom and os.path.exists(custom):
        try:
            return ImageFont.truetype(custom, size=size)
        except OSError:
            pass

    candidates = BOLD_FONT_CANDIDATES if bold else REGULAR_FONT_CANDIDATES
    for path, index in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size, index=index)
            except OSError:
                try:
                    return ImageFont.truetype(path, size=size)
                except OSError:
                    continue

    return ImageFont.load_default(size=size)


def shorten_weather_text(text: str, max_len: int = 7) -> str:
    """Condense verbose CWA weather phrases while preserving meaning."""
    t = text.strip()
    if len(t) <= max_len:
        return t
    replacements = [
        ("午後短暫雷陣雨", "午後雷陣雨"),
        ("短暫陣雨或雷雨", "陣雨或雷雨"),
        ("多雲時陰短暫陣雨", "多雲短暫雨"),
        ("陰時多雲短暫陣雨", "陰短暫陣雨"),
        ("多雲時陰短暫雨", "多雲短暫雨"),
        ("陰時多雲短暫雨", "陰短暫雨"),
        ("晴午後短暫雷陣雨", "午後雷陣雨"),
        ("多雲午後短暫陣雨", "午後短暫雨"),
        ("有局部短暫陣雨", "局部短暫雨"),
        ("有局部短暫雨", "局部短暫雨"),
    ]
    for src, dst in replacements:
        if src in t:
            if len(dst) <= max_len:
                return dst
            t = dst
    if "午後雷陣雨" in t:
        return "午後雷陣雨"[:max_len]
    return t[:max_len]


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    text: str,
    font: ImageFont.ImageFont,
    fill: int = 0,
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    draw.text((round(cx - w / 2.0 - bbox[0]), round(y - bbox[1])), text, font=font, fill=fill)


def _draw_centered_temp(
    draw: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    temp_val: int,
    font: ImageFont.ImageFont,
    fill: int = 0,
    bg_mask: Optional[int] = None,
) -> None:
    """Center the numeric digits of temperature on cx with '°' appended cleanly on the right."""
    num_str = str(temp_val)
    full_str = f"{temp_val}°"
    num_bbox = draw.textbbox((0, 0), num_str, font=font)
    full_bbox = draw.textbbox((0, 0), full_str, font=font)
    num_w = num_bbox[2] - num_bbox[0]
    draw_x = round(cx - num_w / 2.0 - num_bbox[0])
    draw_y = round(y - full_bbox[1])
    if bg_mask is not None:
        pad_x, pad_y = 5, 2
        draw.rectangle(
            [
                draw_x + full_bbox[0] - pad_x,
                draw_y + full_bbox[1] - pad_y,
                draw_x + full_bbox[2] + pad_x,
                draw_y + full_bbox[3] + pad_y,
            ],
            fill=bg_mask,
        )
    draw.text((draw_x, draw_y), full_str, font=font, fill=fill)


def _format_diff(diff: Optional[int]) -> str:
    if diff is None:
        return ""
    if diff > 0:
        return f"↑{diff}°"
    if diff < 0:
        return f"↓{abs(diff)}°"
    return "持平"


def render_dashboard_png(
    data: WeatherDashboardData,
    width: int = 1680,
    height: int = 1264,
    rotate: int = 0,
    invert: bool = False,
    battery_percent: Optional[int] = None,
    font_regular_path: str = "",
    font_bold_path: str = "",
) -> bytes:
    """Render commuter-focused weather data into an 8-bit grayscale, non-interlaced PNG."""
    sx = width / 1680.0
    sy = height / 1264.0
    s = min(sx, sy)

    def px(v: float) -> int:
        return round(v * sx)

    def py(v: float) -> int:
        return round(v * sy)

    def ps(v: float) -> int:
        return max(10, round(v * s))

    def font(pt: float, bold: bool = False) -> ImageFont.ImageFont:
        return _load_font(ps(pt), bold=bold, custom_regular=font_regular_path, custom_bold=font_bold_path)

    img = Image.new("L", (width, height), color=255)
    draw = ImageDraw.Draw(img)

    # E-Ink high-contrast grayscale palette
    INK_BLACK = 0
    INK_DARK = 40
    INK_MUTED = 95
    LINE_MID = 175
    LINE_LIGHT = 212
    FILL_SOFT = 242
    FILL_HIGHLIGHT = 236
    FILL_TRACK = 222

    margin_x = px(52)
    right_x = width - margin_x
    total_w = right_x - margin_x

    # =========================================================================
    # 1. TOP HEADER BAR (y = 32..114)
    # =========================================================================
    f_loc = font(46, bold=True)
    f_date = font(28, bold=False)
    f_meta = font(23, bold=False)

    header_y = py(32)
    draw.text((margin_x, header_y), data.display_name, font=f_loc, fill=INK_BLACK)
    loc_w, _ = _text_size(draw, data.display_name, f_loc)

    date_str = f"{data.updated_at.strftime('%Y 年 %m 月 %d 日')}  {FULL_WEEKDAY_NAMES[data.updated_at.weekday()]}"
    draw.text((margin_x + loc_w + px(26), header_y + py(14)), date_str, font=f_date, fill=INK_DARK)

    cursor_right = right_x
    if battery_percent is not None:
        bat_pct = max(0, min(100, battery_percent))
        bat_txt = f"{bat_pct}%"
        bw, _ = _text_size(draw, bat_txt, f_meta)
        cursor_right -= bw
        draw.text((cursor_right, header_y + py(16)), bat_txt, font=f_meta, fill=INK_DARK)
        glyph_w, glyph_h = px(42), py(21)
        cursor_right -= glyph_w + px(9)
        draw_battery_glyph(img, cursor_right, header_y + py(18), glyph_w, glyph_h, bat_pct, ink=INK_BLACK)
        cursor_right -= px(24)

    station_suffix = f" | {data.station_name}測站" if data.station_name else ""
    update_str = f"更新 {data.updated_at.strftime('%H:%M')}{station_suffix}"
    uw, _ = _text_size(draw, update_str, f_meta)
    draw.text((cursor_right - uw, header_y + py(16)), update_str, font=f_meta, fill=INK_MUTED)

    if data.notice:
        f_notice = font(20, bold=True)
        nw, nh = _text_size(draw, data.notice, f_notice)
        pill_x1 = cursor_right - uw - nw - px(40)
        pill_y1 = header_y + py(11)
        if pill_x1 > margin_x + loc_w + px(390):
            draw.rounded_rectangle(
                [pill_x1, pill_y1, pill_x1 + nw + px(22), pill_y1 + nh + py(12)],
                radius=ps(8),
                outline=INK_BLACK,
                width=2,
                fill=FILL_SOFT,
            )
            draw.text((pill_x1 + px(11), pill_y1 + py(4)), data.notice, font=f_notice, fill=INK_BLACK)

    header_line_y = py(112)
    draw.line([(margin_x, header_line_y), (right_x, header_line_y)], fill=INK_BLACK, width=max(3, ps(4)))

    # =========================================================================
    # 2. TIER 1: CURRENT WEATHER (LEFT) + KEY COMMUTER CARDS (RIGHT)
    # =========================================================================
    t1_top = py(130)
    t1_bottom = py(492)
    split_x = px(786)

    # --- 2A. Left Current Summary ---
    hero_icon_size = ps(178)
    hero_icon_x = margin_x + px(4)
    hero_icon_y = t1_top + py(12)
    draw_weather_icon(
        img,
        hero_icon_x,
        hero_icon_y,
        hero_icon_size,
        weather_code=data.today_weather_code,
        weather_text=data.today_weather_text,
        is_night=data.is_night,
        bg_color=255,
    )

    hero_text_x = hero_icon_x + hero_icon_size + px(28)
    if data.current_temp is not None:
        temp_main = f"{round(data.current_temp)}" if abs(data.current_temp - round(data.current_temp)) < 0.05 else f"{data.current_temp:.1f}"
    else:
        temp_main = f"{data.today_max_temp}"

    f_temp_huge = font(106, bold=True)
    num_bbox = draw.textbbox((0, 0), temp_main, font=f_temp_huge)
    draw.text((hero_text_x, t1_top + py(2)), temp_main, font=f_temp_huge, fill=INK_BLACK)
    f_unit = font(42, bold=True)
    draw.text((hero_text_x + num_bbox[2] + px(10), t1_top + py(16)), "℃", font=f_unit, fill=INK_DARK)

    wx_pt = 36 if len(data.today_weather_text) <= 7 else (30 if len(data.today_weather_text) <= 10 else 25)
    f_today_wx = font(wx_pt, bold=True)
    wx_y = t1_top + py(134)
    draw.text((hero_text_x, wx_y), data.today_weather_text, font=f_today_wx, fill=INK_BLACK)

    if data.today_comfort:
        f_comfort = font(23, bold=False)
        draw.text((hero_text_x, wx_y + py(48)), data.today_comfort, font=f_comfort, fill=INK_MUTED)

    # 4 compact today stats boxes
    m_top = py(374)
    m_bottom = t1_bottom
    left_w = split_x - px(28) - margin_x
    metrics: list[tuple[str, str]] = [
        ("今日高低溫", f"{data.today_max_temp} / {data.today_min_temp}℃"),
        ("體感溫度", f"{data.apparent_temp}℃" if data.apparent_temp is not None else "--"),
        ("目前降雨率", f"{data.today_pop}%" if data.today_pop is not None else "--"),
        ("相對濕度", f"{data.humidity}%" if data.humidity is not None else "--"),
    ]
    m_gap = px(12)
    m_card_w = (left_w - m_gap * 3) // 4
    f_m_lbl = font(20, bold=False)
    f_m_val = font(27, bold=True)

    for idx, (m_lbl, m_val) in enumerate(metrics):
        cx1 = margin_x + idx * (m_card_w + m_gap)
        cx2 = cx1 + m_card_w
        draw.rounded_rectangle([cx1, m_top, cx2, m_bottom], radius=ps(12), fill=FILL_SOFT, outline=LINE_MID, width=2)
        mid_x = (cx1 + cx2) / 2.0
        _draw_centered_text(draw, mid_x, m_top + py(20), m_lbl, f_m_lbl, fill=INK_MUTED)
        _draw_centered_text(draw, mid_x, m_top + py(62), m_val, f_m_val, fill=INK_BLACK)

    # Vertical divider
    draw.line([(split_x, t1_top + py(6)), (split_x, t1_bottom)], fill=LINE_MID, width=2)

    # --- 2B. Right Commuter Focus Cards (中午 / 下班 / 晚間) ---
    right_zone_x = split_x + px(28)
    f_sec = font(26, bold=True)
    f_sub = font(20, bold=False)
    draw.text((right_zone_x, t1_top + py(2)), "重點時段快覽", font=f_sec, fill=INK_BLACK)
    sec_w, _ = _text_size(draw, "重點時段快覽", f_sec)
    draw.text((right_zone_x + sec_w + px(16), t1_top + py(9)), "與目前溫差 / 體感 / 降雨機率", font=f_sub, fill=INK_MUTED)

    c_top = t1_top + py(44)
    c_bottom = t1_bottom
    c_slots = data.commuter_slots[:3]
    c_count = max(1, len(c_slots))
    c_gap = px(14)
    c_w = (right_x - right_zone_x - c_gap * (c_count - 1)) // c_count

    f_c_title = font(25, bold=True)
    f_c_temp = font(38, bold=True)
    f_c_diff = font(21, bold=True)
    f_c_meta = font(20, bold=False)
    f_c_pop = font(22, bold=True)

    for idx, slot in enumerate(c_slots):
        cx1 = right_zone_x + idx * (c_w + c_gap)
        cx2 = cx1 + c_w
        mid_x = (cx1 + cx2) / 2.0
        card_bg = FILL_SOFT if slot.is_primary else 255

        draw.rounded_rectangle(
            [cx1, c_top, cx2, c_bottom],
            radius=ps(14),
            fill=card_bg,
            outline=INK_BLACK if slot.is_primary else LINE_MID,
            width=3 if slot.is_primary else 2,
        )

        # Header pill for primary (e.g. 下班 19:00) vs crisp bold title for others
        if slot.is_primary:
            pill_m = px(14)
            draw.rounded_rectangle(
                [cx1 + pill_m, c_top + py(12), cx2 - pill_m, c_top + py(56)],
                radius=ps(10),
                fill=INK_BLACK,
            )
            _draw_centered_text(draw, mid_x, c_top + py(20), slot.title, f_c_title, fill=255)
        else:
            _draw_centered_text(draw, mid_x, c_top + py(20), slot.title, f_c_title, fill=INK_BLACK)
            draw.line([(cx1 + px(20), c_top + py(58)), (cx2 - px(20), c_top + py(58))], fill=LINE_LIGHT, width=2)

        # Icon
        c_icon = ps(78)
        draw_weather_icon(
            img,
            round(mid_x - c_icon / 2.0),
            c_top + py(68),
            c_icon,
            weather_code=slot.weather_code,
            weather_text=slot.weather_text,
            is_night=slot.is_night,
            bg_color=card_bg,
        )

        # Temp + delta from current temp
        t_str = f"{slot.temp}℃"
        diff_str = _format_diff(slot.temp_diff_from_now)
        tw, _ = _text_size(draw, t_str, f_c_temp)
        if diff_str:
            dw, dh = _text_size(draw, diff_str, f_c_diff)
            pill_w = dw + px(16)
            combo_w = tw + px(10) + pill_w
            start_x = round(mid_x - combo_w / 2.0)
            draw.text((start_x, c_top + py(154)), t_str, font=f_c_temp, fill=INK_BLACK)
            px1 = start_x + tw + px(10)
            py1 = c_top + py(163)
            draw.rounded_rectangle(
                [px1, py1, px1 + pill_w, py1 + dh + py(10)],
                radius=ps(8),
                outline=INK_DARK,
                width=2,
                fill=255,
            )
            _draw_centered_text(draw, px1 + pill_w / 2.0, py1 + py(5), diff_str, f_c_diff, fill=INK_BLACK)
        else:
            _draw_centered_text(draw, mid_x, c_top + py(154), t_str, f_c_temp, fill=INK_BLACK)

        # Apparent temp & short weather condition
        short_wx = shorten_weather_text(slot.weather_text, max_len=6)
        at_prefix = f"體感 {slot.apparent_temp}℃ / " if slot.apparent_temp is not None else ""
        _draw_centered_text(draw, mid_x, c_top + py(214), f"{at_prefix}{short_wx}", f_c_meta, fill=INK_DARK)

        # Rain probability
        pop_y = c_top + py(256)
        if slot.pop is not None:
            p_txt = f"降雨 {slot.pop}%"
            pw, _ = _text_size(draw, p_txt, f_c_pop)
            drop_s = ps(20)
            tot_w = drop_s + px(6) + pw
            sx_p = round(mid_x - tot_w / 2.0)
            p_ink = INK_BLACK if slot.pop >= 40 else INK_MUTED
            draw_raindrop_glyph(img, sx_p, pop_y + py(2), drop_s, ink=p_ink, bg_color=card_bg)
            draw.text((sx_p + drop_s + px(6), pop_y), p_txt, font=f_c_pop, fill=p_ink)
        else:
            _draw_centered_text(draw, mid_x, pop_y, "降雨 --", f_c_meta, fill=INK_MUTED)

    # =========================================================================
    # 3. TIER 2: FULL-WIDTH 12-HOUR HOURLY TIMELINE + TEMPERATURE CURVE
    # =========================================================================
    t2_div_y = py(508)
    draw.line([(margin_x, t2_div_y), (right_x, t2_div_y)], fill=INK_BLACK, width=max(3, ps(3)))

    t2_title_y = t2_div_y + py(14)
    hourly = data.hourly[:12]
    n_hours = max(1, len(hourly))
    draw.text((margin_x, t2_title_y), f"未來 {n_hours} 小時逐時氣溫與降雨", font=f_sec, fill=INK_BLACK)

    legend_txt = "黑底標記：中午 / 下班重點時段"
    lw, _ = _text_size(draw, legend_txt, f_sub)
    draw.text((right_x - lw, t2_title_y + py(6)), legend_txt, font=f_sub, fill=INK_MUTED)

    box_top = py(562)
    box_bottom = py(916)
    draw.rounded_rectangle([margin_x, box_top, right_x, box_bottom], radius=ps(16), fill=255, outline=INK_BLACK, width=2)

    col_w_f = total_w / float(n_hours)
    f_h_time = font(21, bold=True)
    f_h_tag = font(17, bold=True)
    f_h_temp = font(24, bold=True)
    f_h_temp_reg = font(22, bold=True)
    f_h_pop = font(20, bold=True)
    f_h_pop_muted = font(19, bold=False)

    # Highlight vertical columns for milestone hours first
    for idx, h in enumerate(hourly):
        cx1 = round(margin_x + idx * col_w_f)
        cx2 = round(margin_x + (idx + 1) * col_w_f)
        if h.is_milestone:
            # Subtle vertical highlight band inside rounded box
            top_pad = py(4)
            bot_pad = py(4)
            left_pad = px(3) if idx == 0 else 0
            right_pad = px(3) if idx == n_hours - 1 else 0
            draw.rectangle(
                [cx1 + left_pad, box_top + top_pad, cx2 - right_pad, box_bottom - bot_pad],
                fill=FILL_HIGHLIGHT,
            )
        if idx > 0:
            draw.line([(cx1, box_top + py(10)), (cx1, box_bottom - py(10))], fill=LINE_LIGHT, width=1)

    # Compute smooth temperature curve node coordinates
    h_min = min((h.temp for h in hourly), default=16)
    h_max = max((h.temp for h in hourly), default=26)
    h_span = max(2, h_max - h_min)

    curve_top = box_top + py(192)
    curve_bottom = box_bottom - py(76)
    curve_h = max(py(44), curve_bottom - curve_top)

    nodes: list[tuple[float, float]] = []
    for idx, h in enumerate(hourly):
        mid_x = margin_x + (idx + 0.5) * col_w_f
        ratio = (h_max - h.temp) / float(h_span)
        ny = curve_top + ratio * curve_h
        nodes.append((mid_x, ny))

    # Draw 2x-supersampled polyline & markers on curve band so diagonal lines are razor sharp
    band_y1 = curve_top - py(24)
    band_y2 = curve_bottom + py(24)
    band_h = band_y2 - band_y1
    base_crop = img.crop((margin_x, band_y1, right_x, band_y2))
    ss = 2
    hi_band = base_crop.resize((total_w * ss, band_h * ss), resample=Image.Resampling.NEAREST)
    hi_draw = ImageDraw.Draw(hi_band)

    if len(nodes) >= 2:
        pts = [((nx - margin_x) * ss, (ny - band_y1) * ss) for nx, ny in nodes]
        hi_draw.line(pts, fill=INK_BLACK, width=max(5, ps(4) * ss), joint="curve")

    for idx, (nx, ny) in enumerate(nodes):
        hx = (nx - margin_x) * ss
        hy = (ny - band_y1) * ss
        is_m = hourly[idx].is_milestone
        if is_m:
            halo_r = ps(11) * ss
            dot_r = ps(8) * ss
            hi_draw.ellipse([hx - halo_r, hy - halo_r, hx + halo_r, hy + halo_r], fill=FILL_HIGHLIGHT)
            hi_draw.ellipse([hx - dot_r, hy - dot_r, hx + dot_r, hy + dot_r], fill=INK_BLACK)
        else:
            dot_r = ps(6) * ss
            hi_draw.ellipse([hx - dot_r, hy - dot_r, hx + dot_r, hy + dot_r], fill=255, outline=INK_BLACK, width=max(2, ps(2) * ss + 1))

    img.paste(hi_band.resize((total_w, band_h), resample=Image.Resampling.LANCZOS), (margin_x, band_y1))

    # Draw per-hour labels, icons, temperature numbers, and bottom PoP
    for idx, h in enumerate(hourly):
        mid_x = margin_x + (idx + 0.5) * col_w_f
        col_bg = FILL_HIGHLIGHT if h.is_milestone else 255
        time_str = h.time.strftime("%H:%M")

        if h.is_milestone:
            pill_w = min(round(col_w_f) - px(14), px(108))
            px1 = round(mid_x - pill_w / 2.0)
            py1 = box_top + py(12)
            draw.rounded_rectangle([px1, py1, px1 + pill_w, py1 + py(48)], radius=ps(10), fill=INK_BLACK)
            if h.milestone_label:
                _draw_centered_text(draw, mid_x, py1 + py(4), h.milestone_label, f_h_tag, fill=255)
                _draw_centered_text(draw, mid_x, py1 + py(24), time_str, font(18, bold=True), fill=255)
            else:
                _draw_centered_text(draw, mid_x, py1 + py(13), time_str, f_h_time, fill=255)
        else:
            _draw_centered_text(draw, mid_x, box_top + py(24), time_str, f_h_time, fill=INK_DARK)

        # Weather Icon
        h_icon = ps(56)
        draw_weather_icon(
            img,
            round(mid_x - h_icon / 2.0),
            box_top + py(70),
            h_icon,
            weather_code=h.weather_code,
            weather_text=h.weather_text,
            is_night=h.is_night,
            bg_color=col_bg,
        )

        # Temperature label above curve node
        _, ny = nodes[idx]
        _draw_centered_temp(
            draw,
            mid_x,
            ny - py(34),
            h.temp,
            f_h_temp if h.is_milestone else f_h_temp_reg,
            fill=INK_BLACK,
            bg_mask=col_bg,
        )

        # Bottom PoP
        pop_y = box_bottom - py(38)
        if h.pop is not None:
            p_str = f"{h.pop}%"
            is_wet = h.pop >= 40
            f_p = f_h_pop if is_wet else f_h_pop_muted
            p_col = INK_BLACK if is_wet else INK_MUTED
            pw, _ = _text_size(draw, p_str, f_p)
            drop_s = ps(16)
            tot = drop_s + px(4) + pw
            sx_p = round(mid_x - tot / 2.0)
            draw_raindrop_glyph(img, sx_p, pop_y + py(3), drop_s, ink=p_col, bg_color=col_bg)
            draw.text((sx_p + drop_s + px(4), pop_y), p_str, font=f_p, fill=p_col)
        else:
            _draw_centered_text(draw, mid_x, pop_y, "--", f_h_pop_muted, fill=INK_MUTED)

    # =========================================================================
    # 4. TIER 3: NEXT 3 DAYS OUTLOOK (3 WIDE HORIZONTAL CARDS)
    # =========================================================================
    t3_div_y = py(932)
    draw.line([(margin_x, t3_div_y), (right_x, t3_div_y)], fill=INK_BLACK, width=max(3, ps(3)))
    draw.text((margin_x, t3_div_y + py(14)), "未來三天預報", font=f_sec, fill=INK_BLACK)

    d_top = py(984)
    d_bottom = height - py(36)
    days = data.next_days[:3]
    n_days = max(1, len(days))
    d_gap = px(20)
    d_w = (total_w - d_gap * (n_days - 1)) // n_days

    d_min_all = min((d.min_temp for d in days), default=15)
    d_max_all = max((d.max_temp for d in days), default=26)
    d_span = max(2, d_max_all - d_min_all)

    f_d_title = font(34, bold=True)
    f_d_sub = font(21, bold=False)
    f_d_wx = font(27, bold=True)
    f_d_pop = font(22, bold=True)
    f_d_temp = font(26, bold=True)
    f_d_temp_min = font(24, bold=False)

    for idx, day in enumerate(days):
        cx1 = margin_x + idx * (d_w + d_gap)
        cx2 = cx1 + d_w
        draw.rounded_rectangle(
            [cx1, d_top, cx2, d_bottom],
            radius=ps(16),
            fill=255,
            outline=INK_BLACK if idx == 0 else LINE_MID,
            width=3 if idx == 0 else 2,
        )

        # Left column: Day label + date + PoP
        left_x = cx1 + px(26)
        draw.text((left_x, d_top + py(24)), day.weekday_label, font=f_d_title, fill=INK_BLACK)
        draw.text((left_x, d_top + py(76)), day.sub_label, font=f_d_sub, fill=INK_MUTED)

        pop_y = d_top + py(126)
        if day.pop is not None:
            p_ink = INK_BLACK if day.pop >= 40 else INK_DARK
            drop_s = ps(20)
            draw_raindrop_glyph(img, left_x, pop_y + py(3), drop_s, ink=p_ink, bg_color=255)
            draw.text((left_x + drop_s + px(6), pop_y), f"降雨 {day.pop}%", font=f_d_pop, fill=p_ink)
        else:
            draw.text((left_x, pop_y), "降雨 --", font=f_d_sub, fill=INK_MUTED)

        # Center-right: Icon + Full weather text
        d_icon = ps(96)
        icon_x = cx1 + px(178)
        draw_weather_icon(
            img,
            icon_x,
            d_top + py(24),
            d_icon,
            weather_code=day.weather_code,
            weather_text=day.weather_text,
            is_night=False,
            bg_color=255,
        )

        wx_x = icon_x + d_icon + px(16)
        short_d_wx = shorten_weather_text(day.weather_text, max_len=8)
        draw.text((wx_x, d_top + py(38)), short_d_wx, font=f_d_wx, fill=INK_BLACK)
        draw.text((wx_x, d_top + py(84)), f"{day.min_temp} – {day.max_temp}℃", font=f_d_temp, fill=INK_DARK)

        # Bottom horizontal proportional temperature bar across full card width
        bar_y = d_bottom - py(42)
        bar_h = max(10, py(14))
        min_txt = f"{day.min_temp}°"
        max_txt = f"{day.max_temp}°"
        min_w, _ = _text_size(draw, min_txt, f_d_temp_min)
        max_w, _ = _text_size(draw, max_txt, f_d_temp)

        draw.text((left_x, bar_y - py(9)), min_txt, font=f_d_temp_min, fill=INK_DARK)
        draw.text((cx2 - px(24) - max_w, bar_y - py(10)), max_txt, font=f_d_temp, fill=INK_BLACK)

        track_x1 = left_x + min_w + px(14)
        track_x2 = cx2 - px(24) - max_w - px(14)
        track_w = max(px(60), track_x2 - track_x1)

        draw.rounded_rectangle(
            [track_x1, bar_y, track_x2, bar_y + bar_h],
            radius=bar_h // 2,
            fill=FILL_TRACK,
        )

        r_start = (day.min_temp - d_min_all) / float(d_span)
        r_end = (day.max_temp - d_min_all) / float(d_span)
        bx1 = round(track_x1 + r_start * track_w)
        bx2 = max(bx1 + bar_h * 2, round(track_x1 + r_end * track_w))
        bx2 = min(track_x2, bx2)
        draw.rounded_rectangle([bx1, bar_y, bx2, bar_y + bar_h], radius=bar_h // 2, fill=INK_BLACK)

    # =========================================================================
    # 5. POST-PROCESSING FOR KINDLE FRAMEBUFFER
    # =========================================================================
    if invert:
        img = ImageOps.invert(img)

    rot = rotate % 360
    if rot == 90:
        img = img.transpose(Image.Transpose.ROTATE_90)
    elif rot == 180:
        img = img.transpose(Image.Transpose.ROTATE_180)
    elif rot == 270:
        img = img.transpose(Image.Transpose.ROTATE_270)

    if img.mode != "L":
        img = img.convert("L")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
