"""High-contrast procedural weather icons drawn with 2x supersampling for crisp E-Ink display."""

from __future__ import annotations

import math
from PIL import Image, ImageDraw


def classify_cwa_weather_code(code: int, weather_text: str = "") -> str:
    """Map CWA WeatherCode (1..42) and text fallback to canonical icon type."""
    if code == 1:
        return "clear"
    if code in {2, 3}:
        return "partly_cloudy"
    if code in {4, 5, 6, 7}:
        return "cloudy"
    if code in {15, 16, 17, 18, 21, 22, 33, 34, 35, 36, 41} or "雷" in weather_text:
        return "thunderstorm"
    if code in {11, 12, 13, 14, 29, 30, 31, 32, 38, 39} or "豪雨" in weather_text or "大雨" in weather_text:
        return "heavy_rain"
    if code in {8, 9, 10, 19, 20} or "雨" in weather_text:
        return "rain"
    if code in {24, 25, 26, 27, 28} or "霧" in weather_text:
        return "fog"
    if code in {23, 37, 42} or "雪" in weather_text:
        return "snow"
    if "晴" in weather_text and "雲" in weather_text:
        return "partly_cloudy"
    if "晴" in weather_text:
        return "clear"
    return "cloudy"


def _draw_sun(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, stroke: int, ink: int = 0, bg: int = 255) -> None:
    ray_inner = radius * 1.32
    ray_outer = radius * 1.78
    for i in range(8):
        angle = i * (math.pi / 4.0)
        x1 = cx + math.cos(angle) * ray_inner
        y1 = cy + math.sin(angle) * ray_inner
        x2 = cx + math.cos(angle) * ray_outer
        y2 = cy + math.sin(angle) * ray_outer
        draw.line([(x1, y1), (x2, y2)], fill=ink, width=stroke)
    bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
    draw.ellipse(bbox, fill=bg, outline=ink, width=stroke)


def _draw_moon(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, stroke: int, ink: int = 0, bg: int = 255) -> None:
    # Draw filled outer circle then carve crescent with shifted circle and outline carefully
    outer = [cx - radius, cy - radius, cx + radius, cy + radius]
    draw.ellipse(outer, fill=ink)
    cut_r = radius * 0.85
    cut_cx = cx + radius * 0.42
    cut_cy = cy - radius * 0.25
    draw.ellipse([cut_cx - cut_r, cut_cy - cut_r, cut_cx + cut_r, cut_cy + cut_r], fill=bg)
    # Small crisp star
    sx, sy = cx + radius * 0.72, cy - radius * 0.65
    sr = max(4.0, stroke * 0.9)
    draw.line([(sx - sr, sy), (sx + sr, sy)], fill=ink, width=max(2, stroke // 2))
    draw.line([(sx, sy - sr), (sx, sy + sr)], fill=ink, width=max(2, stroke // 2))


def _draw_cloud(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    width: float,
    stroke: int,
    ink: int = 0,
    fill: int = 255,
) -> None:
    """Draw a clean rounded cloud silhouette centered around (cx, cy)."""
    h = width * 0.56
    left = cx - width * 0.48
    right = cx + width * 0.48
    bottom = cy + h * 0.42

    r_left = width * 0.20
    r_mid = width * 0.27
    r_right = width * 0.18

    c_left = (left + r_left, bottom - r_left)
    c_mid = (cx - width * 0.04, bottom - h * 0.52)
    c_right = (right - r_right, bottom - r_right)

    # First draw black outer stroke layer
    for pass_mode in ("outer", "inner"):
        pad = stroke if pass_mode == "outer" else 0
        col = ink if pass_mode == "outer" else fill
        draw.ellipse(
            [c_left[0] - r_left - pad, c_left[1] - r_left - pad, c_left[0] + r_left + pad, c_left[1] + r_left + pad],
            fill=col,
        )
        draw.ellipse(
            [c_mid[0] - r_mid - pad, c_mid[1] - r_mid - pad, c_mid[0] + r_mid + pad, c_mid[1] + r_mid + pad],
            fill=col,
        )
        draw.ellipse(
            [c_right[0] - r_right - pad, c_right[1] - r_right - pad, c_right[0] + r_right + pad, c_right[1] + r_right + pad],
            fill=col,
        )
        draw.rectangle(
            [c_left[0], bottom - r_left * 1.3 - pad, c_right[0], bottom + pad],
            fill=col,
        )


def draw_weather_icon(
    canvas: Image.Image,
    x: int,
    y: int,
    size: int,
    weather_code: int,
    weather_text: str = "",
    is_night: bool = False,
    bg_color: int = 255,
) -> None:
    """Render a crisp 2x-supersampled grayscale weather icon at top-left (x, y) of given square size."""
    scale = 2
    S = size * scale
    icon_img = Image.new("L", (S, S), color=bg_color)
    draw = ImageDraw.Draw(icon_img)
    stroke = max(5, round(S * 0.056))
    ink = 0
    kind = classify_cwa_weather_code(weather_code, weather_text)

    cx, cy = S * 0.5, S * 0.5

    if kind == "clear":
        if is_night:
            _draw_moon(draw, cx, cy, S * 0.28, stroke, ink=ink, bg=bg_color)
        else:
            _draw_sun(draw, cx, cy, S * 0.22, stroke, ink=ink, bg=bg_color)

    elif kind == "partly_cloudy":
        if is_night:
            _draw_moon(draw, S * 0.64, S * 0.33, S * 0.19, stroke, ink=ink, bg=bg_color)
        else:
            _draw_sun(draw, S * 0.35, S * 0.34, S * 0.17, stroke, ink=ink, bg=bg_color)
        _draw_cloud(draw, S * 0.54, S * 0.58, S * 0.68, stroke, ink=ink, fill=bg_color)

    elif kind == "cloudy":
        # Back cloud lightly shaded, front cloud crisp white
        _draw_cloud(draw, S * 0.58, S * 0.42, S * 0.56, max(3, stroke - 1), ink=60, fill=225)
        _draw_cloud(draw, S * 0.46, S * 0.57, S * 0.70, stroke, ink=ink, fill=bg_color)

    elif kind in {"rain", "heavy_rain"}:
        _draw_cloud(draw, S * 0.50, S * 0.42, S * 0.72, stroke, ink=ink, fill=bg_color)
        drops = 4 if kind == "heavy_rain" else 3
        start_x = S * (0.30 if drops == 4 else 0.34)
        step_x = S * (0.14 if drops == 4 else 0.16)
        drop_len = S * (0.17 if kind == "heavy_rain" else 0.13)
        y_top = S * 0.69
        for i in range(drops):
            dx = start_x + i * step_x
            dy = y_top + (S * 0.03 if i % 2 == 1 else 0)
            draw.line([(dx, dy), (dx - S * 0.05, dy + drop_len)], fill=ink, width=stroke)

    elif kind == "thunderstorm":
        _draw_cloud(draw, S * 0.50, S * 0.40, S * 0.72, stroke, ink=ink, fill=238)
        # Lightning bolt in center
        bolt = [
            (S * 0.53, S * 0.56),
            (S * 0.42, S * 0.74),
            (S * 0.51, S * 0.74),
            (S * 0.45, S * 0.91),
            (S * 0.61, S * 0.70),
            (S * 0.51, S * 0.70),
        ]
        draw.polygon(bolt, fill=ink)
        # Side raindrops
        draw.line([(S * 0.30, S * 0.69), (S * 0.26, S * 0.81)], fill=ink, width=max(3, stroke - 1))
        draw.line([(S * 0.71, S * 0.69), (S * 0.67, S * 0.81)], fill=ink, width=max(3, stroke - 1))

    elif kind == "fog":
        _draw_cloud(draw, S * 0.50, S * 0.39, S * 0.66, stroke, ink=ink, fill=bg_color)
        for idx, width_ratio in enumerate((0.62, 0.50, 0.38)):
            ly = S * (0.68 + idx * 0.09)
            half = S * width_ratio * 0.5
            draw.line([(cx - half, ly), (cx + half, ly)], fill=ink, width=stroke)

    elif kind == "snow":
        _draw_cloud(draw, S * 0.50, S * 0.41, S * 0.70, stroke, ink=ink, fill=bg_color)
        for sx in (S * 0.35, S * 0.52, S * 0.68):
            sy = S * 0.76
            r = S * 0.055
            for ang in (0, math.pi / 3, 2 * math.pi / 3):
                draw.line(
                    [(sx - math.cos(ang) * r, sy - math.sin(ang) * r), (sx + math.cos(ang) * r, sy + math.sin(ang) * r)],
                    fill=ink,
                    width=max(3, stroke - 1),
                )

    downsampled = icon_img.resize((size, size), resample=Image.Resampling.LANCZOS)
    canvas.paste(downsampled, (x, y))


def draw_raindrop_glyph(canvas: Image.Image, x: int, y: int, size: int, ink: int = 40, bg_color: int = 255) -> None:
    """Draw a small raindrop icon for PoP percentages."""
    scale = 2
    S = size * scale
    img = Image.new("L", (S, S), color=bg_color)
    draw = ImageDraw.Draw(img)
    cx = S * 0.5
    top = S * 0.12
    r = S * 0.28
    cy = S * 0.62
    draw.polygon([(cx, top), (cx - r * 0.95, cy - r * 0.2), (cx + r * 0.95, cy - r * 0.2)], fill=ink)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ink)
    canvas.paste(img.resize((size, size), resample=Image.Resampling.LANCZOS), (x, y))


def draw_battery_glyph(
    canvas: Image.Image,
    x: int,
    y: int,
    width: int,
    height: int,
    percent: int,
    ink: int = 0,
) -> None:
    """Draw a clean horizontal battery icon on grayscale canvas."""
    draw = ImageDraw.Draw(canvas)
    pct = max(0, min(100, percent))
    tip_w = max(3, width // 12)
    body_w = width - tip_w - 2
    draw.rounded_rectangle([x, y, x + body_w, y + height], radius=4, outline=ink, width=3, fill=255)
    tip_h = max(6, height // 2)
    tip_y = y + (height - tip_h) // 2
    draw.rectangle([x + body_w + 1, tip_y, x + width, tip_y + tip_h], fill=ink)

    pad = 5
    inner_max_w = max(0, body_w - pad * 2)
    fill_w = round(inner_max_w * (pct / 100.0))
    if fill_w > 0:
        draw.rectangle([x + pad, y + pad, x + pad + fill_w, y + height - pad], fill=ink)
