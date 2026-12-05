"""E-Ink optimized grayscale PNG renderer for Kindle Oasis — Large-Type Distance-Readable Edition."""

from __future__ import annotations

import io
import os
from functools import lru_cache
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.icons import draw_battery_glyph, draw_raindrop_glyph, draw_weather_icon
from app.models import WeatherDashboardData

FULL_WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
SHORT_WEEKDAY_CHAR = ["一", "二", "三", "四", "五", "六", "日"]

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


def shorten_weather_text(text: str, max_len: int = 6) -> str:
    """Condense verbose CWA weather phrases for distance readability."""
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
        pad_x, pad_y = 6, 3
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
    """Render high-contrast, large-type weather dashboard for viewing from a distance on 7\" Kindle Oasis."""
    sx = width / 1680.0
    sy = height / 1264.0
    s = min(sx, sy)

    def px(v: float) -> int:
        return round(v * sx)

    def py(v: float) -> int:
        return round(v * sy)

    def ps(v: float) -> int:
        return max(12, round(v * s))

    def font(pt: float, bold: bool = False) -> ImageFont.ImageFont:
        return _load_font(ps(pt), bold=bold, custom_regular=font_regular_path, custom_bold=font_bold_path)

    img = Image.new("L", (width, height), color=255)
    draw = ImageDraw.Draw(img)

    INK_BLACK = 0
    INK_DARK = 25
    INK_SUB = 50
    LINE_DARK = 85
    LINE_MID = 155
    LINE_LIGHT = 200
    FILL_SOFT = 240
    FILL_HIGHLIGHT = 232
    FILL_TRACK = 215

    margin_x = px(28)
    right_x = width - margin_x
    total_w = right_x - margin_x

    # =========================================================================
    # 1. COMPACT TOP HEADER BAR (line moved higher: y = 80)
    # =========================================================================
    f_loc = font(52, bold=True)
    f_date = font(36, bold=True)
    f_meta = font(27, bold=True)

    header_y = py(12)
    loc_bbox = draw.textbbox((0, 0), data.display_name, font=f_loc)
    draw.text((margin_x, header_y - loc_bbox[1]), data.display_name, font=f_loc, fill=INK_BLACK)
    loc_w = loc_bbox[2] - loc_bbox[0]

    date_str = f"{data.updated_at.strftime('%m/%d')} {FULL_WEEKDAY_NAMES[data.updated_at.weekday()]}"
    date_bbox = draw.textbbox((0, 0), date_str, font=f_date)
    draw.text((margin_x + loc_w + px(26), header_y + py(12) - date_bbox[1]), date_str, font=f_date, fill=INK_DARK)

    cursor_right = right_x
    if battery_percent is not None:
        bat_pct = max(0, min(100, battery_percent))
        bat_txt = f"{bat_pct}%"
        b_bbox = draw.textbbox((0, 0), bat_txt, font=f_meta)
        bw = b_bbox[2] - b_bbox[0]
        cursor_right -= bw
        draw.text((cursor_right, header_y + py(19) - b_bbox[1]), bat_txt, font=f_meta, fill=INK_BLACK)
        glyph_w, glyph_h = px(48), py(25)
        cursor_right -= glyph_w + px(10)
        draw_battery_glyph(img, cursor_right, header_y + py(18), glyph_w, glyph_h, bat_pct, ink=INK_BLACK)
        cursor_right -= px(26)

    update_str = f"{data.updated_at.strftime('%H:%M')} 更新"
    u_bbox = draw.textbbox((0, 0), update_str, font=f_meta)
    uw = u_bbox[2] - u_bbox[0]
    draw.text((cursor_right - uw, header_y + py(19) - u_bbox[1]), update_str, font=f_meta, fill=INK_SUB)

    if data.notice:
        f_notice = font(23, bold=True)
        nw, nh = _text_size(draw, data.notice, f_notice)
        pill_x1 = cursor_right - uw - nw - px(40)
        pill_y1 = header_y + py(10)
        if pill_x1 > margin_x + loc_w + px(340):
            draw.rounded_rectangle(
                [pill_x1, pill_y1, pill_x1 + nw + px(22), pill_y1 + nh + py(12)],
                radius=ps(8),
                outline=INK_BLACK,
                width=2,
                fill=FILL_SOFT,
            )
            draw.text((pill_x1 + px(11), pill_y1 + py(4)), data.notice, font=f_notice, fill=INK_BLACK)

    header_line_y = py(78)
    draw.line([(margin_x, header_line_y), (right_x, header_line_y)], fill=INK_BLACK, width=max(4, ps(5)))

    # =========================================================================
    # 2. TIER 1: HUGE CURRENT WEATHER (LEFT) + LARGE COMMUTER CARDS (RIGHT)
    # =========================================================================
    t1_top = py(94)
    t1_bottom = py(496)
    split_x = px(736)

    # --- 2A. Left Current Summary ---
    hero_icon_size = ps(196)
    hero_icon_x = margin_x
    hero_icon_y = t1_top + py(10)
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

    hero_text_x = hero_icon_x + hero_icon_size + px(22)
    if data.current_temp is not None:
        if abs(data.current_temp - round(data.current_temp)) < 0.05:
            temp_main = f"{round(data.current_temp)}"
        else:
            temp_main = f"{data.current_temp:.1f}"
    else:
        temp_main = f"{data.today_max_temp}"

    temp_pt = 142 if len(temp_main) <= 3 else 124
    f_temp_huge = font(temp_pt, bold=True)
    num_bbox = draw.textbbox((0, 0), temp_main, font=f_temp_huge)
    draw.text((hero_text_x, t1_top - py(4)), temp_main, font=f_temp_huge, fill=INK_BLACK)
    f_unit = font(52, bold=True)
    draw.text((hero_text_x + num_bbox[2] + px(10), t1_top + py(14)), "℃", font=f_unit, fill=INK_BLACK)

    wx_pt = 48 if len(data.today_weather_text) <= 5 else (40 if len(data.today_weather_text) <= 8 else 32)
    f_today_wx = font(wx_pt, bold=True)
    draw.text((hero_text_x, t1_top + py(154)), data.today_weather_text, font=f_today_wx, fill=INK_BLACK)

    # 3 large, bold stat boxes at bottom of Left Zone
    m_top = py(338)
    m_bottom = t1_bottom
    left_w = split_x - px(22) - margin_x
    metrics: list[tuple[str, str]] = [
        ("高低溫", f"{data.today_max_temp}/{data.today_min_temp}°"),
        ("體感", f"{data.apparent_temp}℃" if data.apparent_temp is not None else f"{data.humidity or '--'}%"),
        ("降雨 / 濕度", f"{data.today_pop if data.today_pop is not None else 0}%/{data.humidity or '--'}%"),
    ]
    m_gap = px(12)
    m_card_w = (left_w - m_gap * 2) // 3
    f_m_lbl = font(26, bold=True)
    f_m_val = font(40, bold=True)

    for idx, (m_lbl, m_val) in enumerate(metrics):
        cx1 = margin_x + idx * (m_card_w + m_gap)
        cx2 = cx1 + m_card_w
        draw.rounded_rectangle([cx1, m_top, cx2, m_bottom], radius=ps(14), fill=FILL_SOFT, outline=LINE_DARK, width=2)
        mid_x = (cx1 + cx2) / 2.0
        _draw_centered_text(draw, mid_x, m_top + py(22), m_lbl, f_m_lbl, fill=INK_SUB)
        val_font = font(36, bold=True) if len(m_val) >= 7 else f_m_val
        _draw_centered_text(draw, mid_x, m_top + py(76), m_val, val_font, fill=INK_BLACK)

    # Vertical divider
    draw.line([(split_x, t1_top + py(4)), (split_x, t1_bottom)], fill=INK_BLACK, width=3)

    # --- 2B. Right Commuter Focus Cards ---
    right_zone_x = split_x + px(22)
    c_top = t1_top
    c_bottom = t1_bottom
    c_slots = data.commuter_slots[:3]
    c_count = max(1, len(c_slots))
    c_gap = px(14)
    c_w = (right_x - right_zone_x - c_gap * (c_count - 1)) // c_count

    f_c_title = font(33, bold=True)
    f_c_temp = font(56, bold=True)
    f_c_diff = font(28, bold=True)
    f_c_wx = font(28, bold=True)
    f_c_pop = font(31, bold=True)

    for idx, slot in enumerate(c_slots):
        cx1 = right_zone_x + idx * (c_w + c_gap)
        cx2 = cx1 + c_w
        mid_x = (cx1 + cx2) / 2.0
        card_bg = FILL_SOFT if slot.is_primary else 255

        draw.rounded_rectangle(
            [cx1, c_top, cx2, c_bottom],
            radius=ps(16),
            fill=card_bg,
            outline=INK_BLACK if slot.is_primary else LINE_DARK,
            width=4 if slot.is_primary else 2,
        )

        if slot.is_primary:
            pill_m = px(12)
            draw.rounded_rectangle(
                [cx1 + pill_m, c_top + py(12), cx2 - pill_m, c_top + py(68)],
                radius=ps(12),
                fill=INK_BLACK,
            )
            _draw_centered_text(draw, mid_x, c_top + py(22), slot.title, f_c_title, fill=255)
        else:
            _draw_centered_text(draw, mid_x, c_top + py(22), slot.title, f_c_title, fill=INK_BLACK)
            draw.line([(cx1 + px(18), c_top + py(70)), (cx2 - px(18), c_top + py(70))], fill=LINE_MID, width=2)

        c_icon = ps(96)
        draw_weather_icon(
            img,
            round(mid_x - c_icon / 2.0),
            c_top + py(82),
            c_icon,
            weather_code=slot.weather_code,
            weather_text=slot.weather_text,
            is_night=slot.is_night,
            bg_color=card_bg,
        )

        t_str = f"{slot.temp}°"
        diff_str = _format_diff(slot.temp_diff_from_now)
        tw, _ = _text_size(draw, t_str, f_c_temp)
        if diff_str:
            dw, dh = _text_size(draw, diff_str, f_c_diff)
            pill_w = dw + px(18)
            combo_w = tw + px(8) + pill_w
            start_x = round(mid_x - combo_w / 2.0)
            draw.text((start_x, c_top + py(190)), t_str, font=f_c_temp, fill=INK_BLACK)
            px1 = start_x + tw + px(8)
            py1 = c_top + py(202)
            draw.rounded_rectangle(
                [px1, py1, px1 + pill_w, py1 + dh + py(12)],
                radius=ps(9),
                outline=INK_BLACK,
                width=2,
                fill=255,
            )
            _draw_centered_text(draw, px1 + pill_w / 2.0, py1 + py(6), diff_str, f_c_diff, fill=INK_BLACK)
        else:
            _draw_centered_text(draw, mid_x, c_top + py(190), t_str, f_c_temp, fill=INK_BLACK)

        short_wx = shorten_weather_text(slot.weather_text, max_len=5)
        at_txt = f"體感{slot.apparent_temp}° {short_wx}" if slot.apparent_temp is not None else short_wx
        wx_slot_font = font(25, bold=True) if len(at_txt) >= 9 else f_c_wx
        _draw_centered_text(draw, mid_x, c_top + py(276), at_txt, wx_slot_font, fill=INK_DARK)

        pop_y = c_top + py(334)
        if slot.pop is not None:
            p_txt = f"降雨 {slot.pop}%"
            pw, _ = _text_size(draw, p_txt, f_c_pop)
            drop_s = ps(26)
            tot_w = drop_s + px(8) + pw
            sx_p = round(mid_x - tot_w / 2.0)
            p_ink = INK_BLACK if slot.pop >= 30 else INK_SUB
            draw_raindrop_glyph(img, sx_p, pop_y + py(3), drop_s, ink=p_ink, bg_color=card_bg)
            draw.text((sx_p + drop_s + px(8), pop_y), p_txt, font=f_c_pop, fill=p_ink)

    # =========================================================================
    # 3. TIER 2: EXPANDED 12-HOUR HOURLY CHART WITH LARGE POP% (y = 514..1062)
    # =========================================================================
    box_top = py(514)
    box_bottom = py(1062)
    draw.rounded_rectangle([margin_x, box_top, right_x, box_bottom], radius=ps(16), fill=255, outline=INK_BLACK, width=3)

    hourly = data.hourly[:12]
    n_hours = max(1, len(hourly))
    col_w_f = total_w / float(n_hours)

    f_h_time = font(32, bold=True)
    f_h_tag = font(23, bold=True)
    f_h_m_time = font(28, bold=True)
    f_h_temp = font(38, bold=True)
    f_h_pop_big = font(34, bold=True)
    f_h_pop_100 = font(29, bold=True)

    pop_band_top = box_bottom - py(82)

    for idx, h in enumerate(hourly):
        cx1 = round(margin_x + idx * col_w_f)
        cx2 = round(margin_x + (idx + 1) * col_w_f)
        if h.is_milestone:
            left_pad = px(3) if idx == 0 else 0
            right_pad = px(3) if idx == n_hours - 1 else 0
            draw.rectangle(
                [cx1 + left_pad, box_top + py(4), cx2 - right_pad, box_bottom - py(4)],
                fill=FILL_HIGHLIGHT,
            )
        if idx > 0:
            draw.line([(cx1, box_top + py(8)), (cx1, box_bottom - py(8))], fill=LINE_LIGHT, width=2)

    # Subtle horizontal separator above the enlarged hourly PoP row
    draw.line([(margin_x + px(4), pop_band_top), (right_x - px(4), pop_band_top)], fill=LINE_LIGHT, width=2)

    h_min = min((h.temp for h in hourly), default=16)
    h_max = max((h.temp for h in hourly), default=26)
    h_span = max(2, h_max - h_min)

    curve_top = box_top + py(258)
    curve_bottom = pop_band_top - py(36)
    curve_h = max(py(72), curve_bottom - curve_top)

    nodes: list[tuple[float, float]] = []
    for idx, h in enumerate(hourly):
        mid_x = margin_x + (idx + 0.5) * col_w_f
        ratio = (h_max - h.temp) / float(h_span)
        ny = curve_top + ratio * curve_h
        nodes.append((mid_x, ny))

    # 2x-supersampled thick polyline + bold markers
    band_y1 = curve_top - py(28)
    band_y2 = curve_bottom + py(28)
    band_h = band_y2 - band_y1
    base_crop = img.crop((margin_x, band_y1, right_x, band_y2))
    ss = 2
    hi_band = base_crop.resize((total_w * ss, band_h * ss), resample=Image.Resampling.NEAREST)
    hi_draw = ImageDraw.Draw(hi_band)

    if len(nodes) >= 2:
        pts = [((nx - margin_x) * ss, (ny - band_y1) * ss) for nx, ny in nodes]
        hi_draw.line(pts, fill=INK_BLACK, width=max(8, ps(6) * ss), joint="curve")

    for idx, (nx, ny) in enumerate(nodes):
        hx = (nx - margin_x) * ss
        hy = (ny - band_y1) * ss
        is_m = hourly[idx].is_milestone
        if is_m:
            halo_r = ps(13) * ss
            dot_r = ps(10) * ss
            hi_draw.ellipse([hx - halo_r, hy - halo_r, hx + halo_r, hy + halo_r], fill=FILL_HIGHLIGHT)
            hi_draw.ellipse([hx - dot_r, hy - dot_r, hx + dot_r, hy + dot_r], fill=INK_BLACK)
        else:
            dot_r = ps(7) * ss
            hi_draw.ellipse([hx - dot_r, hy - dot_r, hx + dot_r, hy + dot_r], fill=255, outline=INK_BLACK, width=max(4, ps(3) * ss))

    img.paste(hi_band.resize((total_w, band_h), resample=Image.Resampling.LANCZOS), (margin_x, band_y1))

    for idx, h in enumerate(hourly):
        mid_x = margin_x + (idx + 0.5) * col_w_f
        col_bg = FILL_HIGHLIGHT if h.is_milestone else 255
        hr_str = f"{h.time.hour:02d}時"

        if h.is_milestone:
            pill_w = min(round(col_w_f) - px(10), px(122))
            px1 = round(mid_x - pill_w / 2.0)
            py1 = box_top + py(10)
            draw.rounded_rectangle([px1, py1, px1 + pill_w, py1 + py(70)], radius=ps(12), fill=INK_BLACK)
            if h.milestone_label:
                _draw_centered_text(draw, mid_x, py1 + py(7), h.milestone_label, f_h_tag, fill=255)
                _draw_centered_text(draw, mid_x, py1 + py(36), hr_str, f_h_m_time, fill=255)
            else:
                _draw_centered_text(draw, mid_x, py1 + py(20), hr_str, f_h_time, fill=255)
        else:
            _draw_centered_text(draw, mid_x, box_top + py(26), hr_str, f_h_time, fill=INK_BLACK)

        # Weather Icon
        h_icon = ps(76)
        draw_weather_icon(
            img,
            round(mid_x - h_icon / 2.0),
            box_top + py(92),
            h_icon,
            weather_code=h.weather_code,
            weather_text=h.weather_text,
            is_night=h.is_night,
            bg_color=col_bg,
        )

        # Large Temperature above curve node
        _, ny = nodes[idx]
        _draw_centered_temp(
            draw,
            mid_x,
            ny - py(50),
            h.temp,
            f_h_temp,
            fill=INK_BLACK,
            bg_mask=col_bg,
        )

        # Enlarged Bottom Hourly PoP (34pt Bold!)
        if h.pop is not None:
            p_str = f"{h.pop}%"
            is_wet = h.pop >= 40
            f_p = f_h_pop_100 if h.pop >= 100 else f_h_pop_big
            p_col = INK_BLACK if is_wet else INK_SUB
            p_bbox = draw.textbbox((0, 0), p_str, font=f_p)
            pw = p_bbox[2] - p_bbox[0]
            ph = p_bbox[3] - p_bbox[1]
            drop_s = ps(23 if h.pop < 100 else 20)
            tot = drop_s + px(4) + pw
            sx_p = round(mid_x - tot / 2.0)
            pop_text_y = pop_band_top + (py(82) - ph) // 2 - p_bbox[1]
            drop_y = pop_band_top + (py(82) - drop_s) // 2
            draw_raindrop_glyph(img, sx_p, drop_y, drop_s, ink=p_col, bg_color=col_bg)
            draw.text((sx_p + drop_s + px(4) - p_bbox[0], pop_text_y), p_str, font=f_p, fill=p_col)
        else:
            _draw_centered_text(draw, mid_x, pop_band_top + py(24), "--", f_h_pop_big, fill=INK_SUB)

    # =========================================================================
    # 4. TIER 3: COMPACT 3-DAY STRIP AT BOTTOM (y = 1078..1244, height = 166px)
    # =========================================================================
    d_top = py(1078)
    d_bottom = height - py(20)
    days = data.next_days[:3]
    n_days = max(1, len(days))
    d_gap = px(16)
    d_w = (total_w - d_gap * (n_days - 1)) // n_days

    f_d_title = font(35, bold=True)
    f_d_sub = font(23, bold=True)
    f_d_wx = font(28, bold=True)
    f_d_temp = font(34, bold=True)
    f_d_pop = font(27, bold=True)

    for idx, day in enumerate(days):
        cx1 = margin_x + idx * (d_w + d_gap)
        cx2 = cx1 + d_w
        draw.rounded_rectangle(
            [cx1, d_top, cx2, d_bottom],
            radius=ps(14),
            fill=255,
            outline=INK_BLACK if idx == 0 else LINE_DARK,
            width=3 if idx == 0 else 2,
        )

        # Column 1: Day label + compact MM/DD(週)
        left_x = cx1 + px(20)
        draw.text((left_x, d_top + py(28)), day.weekday_label, font=f_d_title, fill=INK_BLACK)
        compact_date = f"{day.target_date.strftime('%m/%d')}({SHORT_WEEKDAY_CHAR[day.target_date.weekday()]})"
        draw.text((left_x, d_top + py(96)), compact_date, font=f_d_sub, fill=INK_SUB)

        # Column 2: Compact Weather Icon vertically centered
        d_icon = ps(88)
        icon_x = cx1 + px(148)
        icon_y = d_top + (d_bottom - d_top - d_icon) // 2
        draw_weather_icon(
            img,
            icon_x,
            icon_y,
            d_icon,
            weather_code=day.weather_code,
            weather_text=day.weather_text,
            is_night=False,
            bg_color=255,
        )

        # Column 3: Top row = Weather + PoP | Bottom row = Bold Temp Range
        info_x = icon_x + d_icon + px(16)
        short_d_wx = shorten_weather_text(day.weather_text, max_len=6)
        draw.text((info_x, d_top + py(28)), short_d_wx, font=f_d_wx, fill=INK_BLACK)

        # Bottom line: Temp range + right-aligned PoP
        draw.text((info_x, d_top + py(90)), f"{day.min_temp}–{day.max_temp}℃", font=f_d_temp, fill=INK_BLACK)

        if day.pop is not None:
            p_str = f"{day.pop}%"
            p_ink = INK_BLACK if day.pop >= 30 else INK_SUB
            pw, _ = _text_size(draw, p_str, f_d_pop)
            drop_s = ps(22)
            px_right = cx2 - px(20) - pw
            py_pop = d_top + py(95)
            draw_raindrop_glyph(img, px_right - drop_s - px(5), py_pop + py(3), drop_s, ink=p_ink, bg_color=255)
            draw.text((px_right, py_pop), p_str, font=f_d_pop, fill=p_ink)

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
