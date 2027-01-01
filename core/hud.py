"""Movable cross-platform holographic floating orb for JARVIS v5."""
from __future__ import annotations

import json
import logging
import math
import queue
import sys
import threading
from pathlib import Path
from typing import Callable, Dict, Optional


STATE_COLORS: Dict[str, tuple[str, str, str]] = {
    # (outer glow, inner core, accent highlight)
    "IDLE": ("#00d9ff", "#074b72", "#67e8f9"),
    "LISTENING": ("#00e5ff", "#064e78", "#7dd3fc"),
    "THINKING": ("#00e5ff", "#083344", "#a5f3fc"),
    "SPEAKING": ("#38bdf8", "#0c4a6e", "#bae6fd"),
    "ERROR": ("#38bdf8", "#0c4a6e", "#7dd3fc"),
}




def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _draw_iron_hud_reticle(
    base_rgba,
    cx: float,
    cy: float,
    radius: float,
    t: float,
    pulse: float,
    outer_c: str,
    inner_c: str,
    accent_c: str,
    state: str,
) -> None:
    """Draw a razor-sharp, cinema-grade Iron Man / JARVIS holographic HUD reticle (zero overlaps)."""
    from PIL import Image, ImageDraw, ImageFilter

    W, H = base_rgba.size
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bloom = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    crisp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    bd = ImageDraw.Draw(bloom)
    cd = ImageDraw.Draw(crisp)

    o_rgb = _hex_to_rgb(outer_c)      # Bright cyan (#00d9ff / #00e5ff)
    a_rgb = _hex_to_rgb(accent_c)     # Ice cyan (#67e8f9 / #a5f3fc)
    cobalt = (29, 98, 255)            # Deep Stark electric blue
    white_cyan = (232, 252, 255)      # Hot specular core
    sc = radius / 48.0

    spin_mult = 2.2 if state == "THINKING" else (1.45 if state in {"LISTENING", "SPEAKING"} else 0.65)
    ang = (t * 42.0 * spin_mult) % 360.0
    rev = (-ang * 0.65) % 360.0

    # 1. Subtle deep-cobalt optical aura (keeps dark contrast crisp, never muddy)
    for r_m, col, alpha, w_m in (
        (0.68, cobalt, 48, 3.2),
        (0.46, o_rgb, 62, 2.4),
        (0.24, a_rgb, 80, 2.0),
    ):
        rr = radius * r_m
        ad.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(*col, alpha), width=max(1, int(w_m * sc)))

    # 2. Outer HUD Lane (r = 0.75..0.95) — 3 non-overlapping sector brackets locked to `ang`
    for offset_a, span_a, col in (
        (205, 36, o_rgb),
        (325, 34, cobalt),
        (85, 32, cobalt),
    ):
        sa = ang + offset_a
        ri, ro = radius * 0.76, radius * 0.94
        bd.arc([cx - ro, cy - ro, cx + ro, cy + ro], start=sa, end=sa + span_a, fill=(*col, 140), width=max(1, int(2.0 * sc)))
        cd.arc([cx - ro, cy - ro, cx + ro, cy + ro], start=sa, end=sa + span_a, fill=(*col, 235), width=max(1, int(1.0 * sc)))
        cd.arc([cx - ri, cy - ri, cx + ri, cy + ri], start=sa, end=sa + span_a, fill=(*col, 120), width=max(1, int(0.75 * sc)))
        for edge_a in (sa, sa + span_a):
            rad = math.radians(edge_a)
            cd.line(
                [cx + math.cos(rad) * ri, cy + math.sin(rad) * ri, cx + math.cos(rad) * ro, cy + math.sin(rad) * ro],
                fill=(*col, 200),
                width=max(1, int(0.85 * sc)),
            )

    # 3. Dedicated Open-Gap Dotted Radar Arcs (positioned strictly in the gaps between the 3 sectors)
    for gap_start, gap_span in ((ang + 253, 56), (ang + 129, 53)):
        rr = radius * 0.88
        steps = 16
        for i in range(steps + 1):
            a_rad = math.radians(gap_start + (gap_span * i / steps))
            px = cx + math.cos(a_rad) * rr
            py = cy + math.sin(a_rad) * rr
            d = max(0.7, 0.85 * sc)
            cd.ellipse([px - d, py - d, px + d, py + d], fill=(*a_rgb, 210))

    # 4. Dedicated Open-Gap Precision Telemetry Pointers (start cleanly outside 0.735 ring — zero ring/tick crossing)
    for ray_offset, r_from, r_to, node_r in (
        (16, 0.765, 0.94, 1.65),
        (194, 0.765, 0.93, 1.45),
    ):
        rad = math.radians(ang + ray_offset)
        x0, y0 = cx + math.cos(rad) * (radius * r_from), cy + math.sin(rad) * (radius * r_from)
        x1, y1 = cx + math.cos(rad) * (radius * r_to), cy + math.sin(rad) * (radius * r_to)
        bd.line([x0, y0, x1, y1], fill=(*o_rgb, 145), width=max(1, int(1.7 * sc)))
        cd.line([x0, y0, x1, y1], fill=(*white_cyan, 235), width=max(1, int(0.85 * sc)))
        nr = node_r * sc
        bd.ellipse([x1 - nr * 1.45, y1 - nr * 1.45, x1 + nr * 1.45, y1 + nr * 1.45], fill=(*o_rgb, 155))
        cd.ellipse([x1 - nr, y1 - nr, x1 + nr, y1 + nr], fill=(*white_cyan, 255))

    # 5. Razor-Sharp 60-Tick Precision Compass Ring (r = 0.635..0.708 — clean gaps to both 0.605 and 0.735 rings)
    r_tick_in = radius * 0.635
    r_tick_out = radius * 0.678
    for i in range(60):
        a_rad = math.radians(i * 6.0 + rev * 0.4)
        is_major = (i % 5 == 0)
        ro = r_tick_out + (1.45 * sc if is_major else 0.0)
        x0, y0 = cx + math.cos(a_rad) * r_tick_in, cy + math.sin(a_rad) * r_tick_in
        x1, y1 = cx + math.cos(a_rad) * ro, cy + math.sin(a_rad) * ro
        cd.line([x0, y0, x1, y1], fill=(*a_rgb, 215 if is_major else 110), width=max(1, int((1.05 if is_major else 0.65) * sc)))

    # 6. Hairline Concentric Targeting Rings (strictly separated radii)
    for r_f, col, w, alpha in (
        (0.735, cobalt, 0.9, 175),
        (0.605, o_rgb, 1.25, 235),
        (0.475, cobalt, 0.85, 190),
        (0.350, o_rgb, 1.1, 225),
        (0.215, a_rgb, 0.9, 210),
    ):
        rr = radius * r_f
        cd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(*col, alpha), width=max(1, int(w * sc)))

    # 7. Signature Stark Glowing Arc Segments (tight optical bloom + hot core)
    r_mid = radius * 0.605
    bd.arc([cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid], start=ang + 150, end=ang + 235, fill=(*o_rgb, 210), width=max(2, int(3.4 * sc)))
    cd.arc([cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid], start=ang + 154, end=ang + 231, fill=(*white_cyan, 255), width=max(1, int(1.6 * sc)))

    r_in_arc = radius * 0.41
    bd.arc([cx - r_in_arc, cy - r_in_arc, cx + r_in_arc, cy + r_in_arc], start=rev - 25, end=rev + 100, fill=(*o_rgb, 220), width=max(2, int(4.0 * sc)))
    cd.arc([cx - r_in_arc, cy - r_in_arc, cx + r_in_arc, cy + r_in_arc], start=rev - 20, end=rev + 95, fill=(*a_rgb, 255), width=max(1, int(2.2 * sc)))

    # Inner segmented crosshair ticks (r = 0.242..0.322 — clean gaps to both 0.215 and 0.350 rings)
    for k in range(4):
        rad = math.radians(rev + k * 90 + 45)
        cd.line(
            [cx + math.cos(rad) * (radius * 0.242), cy + math.sin(rad) * (radius * 0.242),
             cx + math.cos(rad) * (radius * 0.322), cy + math.sin(rad) * (radius * 0.322)],
            fill=(*o_rgb, 180),
            width=max(1, int(0.8 * sc)),
        )

    # 8. Luminous Targeting Core
    cr_out = radius * (0.115 + pulse * 0.018)
    bd.ellipse([cx - cr_out * 1.4, cy - cr_out * 1.4, cx + cr_out * 1.4, cy + cr_out * 1.4], fill=(*o_rgb, 150))
    cd.ellipse([cx - cr_out, cy - cr_out, cx + cr_out, cy + cr_out], fill=(*_hex_to_rgb(inner_c), 255), outline=(*o_rgb, 255), width=max(1, int(1.1 * sc)))
    cr_in = radius * 0.048
    cd.ellipse([cx - cr_in, cy - cr_in, cx + cr_in, cy + cr_in], fill=(*white_cyan, 255))

    # Controlled optical bloom (tight radius = cinema crispness, zero muddiness)
    base_rgba.alpha_composite(aura.filter(ImageFilter.GaussianBlur(radius=max(1.2, 3.2 * sc))))
    base_rgba.alpha_composite(bloom.filter(ImageFilter.GaussianBlur(radius=max(0.8, 1.35 * sc))))
    base_rgba.alpha_composite(crisp)


def _render_orb_pil(size: int, t: float, pulse: float, outer_c: str, inner_c: str, accent_c: str, bg_key: str, state: str):
    """Render a crisp 4x-supersampled Iron Man / JARVIS holographic HUD reticle orb via Pillow."""
    from PIL import Image

    ss = 4
    S = max(96, int(round(size * ss)))
    bg_rgb = _hex_to_rgb(bg_key) if bg_key.startswith("#") else (1, 2, 3)
    base = Image.new("RGBA", (S, S), (*bg_rgb, 255))
    _draw_iron_hud_reticle(base, S / 2.0, S / 2.0, S * 0.46, t, pulse, outer_c, inner_c, accent_c, state)
    return base.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)


def _render_hud_banner_pil(
    orb_size: int,
    banner_w: int,
    t: float,
    pulse: float,
    outer_c: str,
    inner_c: str,
    accent_c: str,
    bg_key: str,
    state: str,
    expand_left: bool = False,
):
    """Render expanded active JARVIS HUD: razor-sharp Iron Man orb + chamfered status & waveform wing (zero overlap)."""
    from PIL import Image, ImageDraw, ImageFilter

    ss = 3
    total_w = orb_size + banner_w
    W, H = int(total_w * ss), int(orb_size * ss)
    bg_rgb = _hex_to_rgb(bg_key) if bg_key.startswith("#") else (1, 2, 3)
    base = Image.new("RGBA", (W, H), (*bg_rgb, 255))

    o_rgb = _hex_to_rgb(outer_c)
    a_rgb = _hex_to_rgb(accent_c)
    cobalt = (29, 98, 255)
    white_cyan = (232, 252, 255)

    orb_r = (orb_size * ss) * 0.45
    orb_cx = (W - (orb_size * ss) / 2.0) if expand_left else ((orb_size * ss) / 2.0)
    orb_cy = H / 2.0

    wing_bloom = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    wing_crisp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    wbd = ImageDraw.Draw(wing_bloom)
    wcd = ImageDraw.Draw(wing_crisp)

    # Ultra-short, slim HUD tag with strict zero-overlap clearance across all 360° rotation angles
    sc = (orb_size / 96.0) * ss
    pad_y = int(H * 0.35)
    y0, y1 = pad_y, H - pad_y
    ch = int(6.5 * sc)
    gap_edge = orb_r * 1.12

    if expand_left:
        x0 = int(3.0 * sc)
        x1 = int(orb_cx - gap_edge)
        poly = [(x0 + ch, y0), (x1, y0), (x1, y1), (x0 + ch, y1), (x0, y1 - ch), (x0, y0 + ch)]
        inner_poly = [(x0 + ch + 1.6 * sc, y0 + 1.8 * sc), (x1 - 1.6 * sc, y0 + 1.8 * sc), (x1 - 1.6 * sc, y1 - 1.8 * sc), (x0 + ch + 1.6 * sc, y1 - 1.8 * sc), (x0 + 1.8 * sc, y1 - ch - 1.2 * sc), (x0 + 1.8 * sc, y0 + ch + 1.2 * sc)]
    else:
        x0 = int(orb_cx + gap_edge)
        x1 = W - int(3.0 * sc)
        poly = [(x0, y0), (x1 - ch, y0), (x1, y0 + ch), (x1, y1 - ch), (x1 - ch, y1), (x0, y1)]
        inner_poly = [(x0 + 1.6 * sc, y0 + 1.8 * sc), (x1 - ch - 1.6 * sc, y0 + 1.8 * sc), (x1 - 1.8 * sc, y0 + ch + 1.2 * sc), (x1 - 1.8 * sc, y1 - ch - 1.2 * sc), (x1 - ch - 1.6 * sc, y1 - 1.8 * sc), (x0 + 1.6 * sc, y1 - 1.8 * sc)]

    # Dark translucent obsidian glass fill + razor-sharp double tech border
    wcd.polygon(poly, fill=(4, 14, 30, 238))
    wbd.line(poly + [poly[0]], fill=(*o_rgb, 185), width=max(2, int(2.1 * sc)))
    wcd.line(poly + [poly[0]], fill=(*a_rgb, 255), width=max(1, int(1.1 * sc)))
    wcd.line(inner_poly + [inner_poly[0]], fill=(*cobalt, 175), width=max(1, int(0.65 * sc)))

    # Crisp glowing top rail & bottom diagonal tech-stripe ticks (////)
    bar_x0 = x0 + int((9 if expand_left else 6.5) * sc)
    bar_x1 = x1 - int((6.5 if expand_left else 9) * sc)
    wbd.line([(bar_x0, y0 - 1.5 * sc), (bar_x0 + int(18 * sc), y0 - 1.5 * sc)], fill=(*o_rgb, 180), width=max(2, int(1.6 * sc)))
    wcd.line([(bar_x0, y0 - 1.5 * sc), (bar_x0 + int(18 * sc), y0 - 1.5 * sc)], fill=(*white_cyan, 250), width=max(1, int(0.8 * sc)))
    for i in range(4):
        sx = bar_x1 - int((17 - i * 4.2) * sc)
        wcd.line([(sx, y1 + 1.4 * sc), (sx + 2.4 * sc, y1 - 1.6 * sc)], fill=(*o_rgb, 240), width=max(1, int(1.1 * sc)))

    # Twin horizontal energy connector rails bridging ONLY the clean gap (0.985*R -> wing edge)
    for dy in (-1.8 * sc, 1.8 * sc):
        bx_a = orb_cx + (-(orb_r * 0.985) if expand_left else (orb_r * 0.985))
        bx_b = x1 if expand_left else x0
        wbd.line([(bx_a, orb_cy + dy), (bx_b, orb_cy + dy)], fill=(*o_rgb, 175), width=max(1, int(1.35 * sc)))
        wcd.line([(bx_a, orb_cy + dy), (bx_b, orb_cy + dy)], fill=(*white_cyan, 235), width=max(1, int(0.65 * sc)))

    # Crisp glowing status text ("Listening...", "Thinking...", "Speaking...")
    label_map = {
        "LISTENING": "Listening...",
        "THINKING": "Thinking...",
        "SPEAKING": "Speaking...",
        "ERROR": "Standby...",
    }
    label_txt = label_map.get(state, "Listening...")
    font_px = max(9, int(9.4 * sc))
    font = _get_oled_font(font_px)
    tx = x0 + int((8.5 if expand_left else 6.0) * sc)
    ty = orb_cy - font_px * 0.58
    wbd.text((tx, ty), label_txt, fill=(*o_rgb, 190), font=font)
    wcd.text((tx, ty), label_txt, fill=(*white_cyan, 255), font=font)

    # Micro 7-bar symmetric neon waveform spectrum with guaranteed >= 7px clearance from text
    txt_right = wcd.textbbox((tx, ty), label_txt, font=font)[2]
    wf_x1 = x1 - int((5.0 if expand_left else 7.0) * sc)
    wf_x0 = max(txt_right + int(7.0 * sc), wf_x1 - int(16.0 * sc))
    n_bars = 7
    step_x = max(1.0, (wf_x1 - wf_x0) / max(1, n_bars - 1))
    max_half_h = (y1 - y0) * 0.34
    for i in range(n_bars):
        norm_pos = (i - (n_bars - 1) / 2.0) / max(1.0, (n_bars - 1) / 2.0)
        envelope = max(0.20, math.cos(norm_pos * math.pi * 0.48) ** 1.55)
        if state == "THINKING":
            wave = 0.22 + 0.78 * abs(math.sin(t * 4.5 - i * 0.78))
        elif state == "SPEAKING":
            wave = 0.18 + 0.82 * abs(math.sin(t * 7.8 + i * 1.05) * math.cos(t * 3.2 - i * 0.42))
        else:
            wave = 0.20 + 0.80 * abs(math.sin(t * 5.4 + i * 0.88))
        bh = max(1.6 * sc, int(max_half_h * envelope * wave))
        bx = wf_x0 + i * step_x
        wbd.line([(bx, orb_cy - bh), (bx, orb_cy + bh)], fill=(*o_rgb, 195), width=max(1, int(1.7 * sc)))
        wcd.line([(bx, orb_cy - bh), (bx, orb_cy + bh)], fill=(*white_cyan, 250), width=max(1, int(0.85 * sc)))

    base.alpha_composite(wing_bloom.filter(ImageFilter.GaussianBlur(radius=1.3 * sc)))
    base.alpha_composite(wing_crisp)

    # Draw live Iron Man HUD orb cleanly beside the wing
    _draw_iron_hud_reticle(base, orb_cx, orb_cy, orb_r, t, pulse, outer_c, inner_c, accent_c, state)

    return base.convert("RGB").resize((total_w, orb_size), Image.Resampling.LANCZOS)


_OLED_FONT_CACHE: Dict[int, object] = {}


def _get_oled_font(px: int):
    """Load a clean bold sans font for the OLED bot screen (cached)."""
    if px in _OLED_FONT_CACHE:
        return _OLED_FONT_CACHE[px]
    from PIL import ImageFont
    candidates = (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    )
    font = None
    for fp in candidates:
        try:
            font = ImageFont.truetype(fp, px)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    _OLED_FONT_CACHE[px] = font
    return font


def _render_bot_frame(base_bot_rgba, size: int, state: str, t: float, bg_rgb: tuple[int, int, int] = (1, 2, 3)):
    """Composite a silky anti-aliased glowing OLED face inside the blank Obsidian Glass Bot Head."""
    from PIL import Image, ImageDraw, ImageFilter

    S = base_bot_rgba.width  # 256px master canvas for crisp downsampling
    # Symmetrical pitch-black OLED glass interior bounds measured on 256x256 master
    cx = S * 0.498
    cy = S * 0.512
    screen_w = S * 0.56

    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    fd = ImageDraw.Draw(fg)

    st = (state or "IDLE").upper()

    if st == "LISTENING":
        # Crisp glowing emerald-cyan LISTENING text + 5 live rounded sound bars
        text_col = (110, 255, 224, 255)
        bloom_col = (0, 255, 184, 195)
        font = _get_oled_font(int(round(S * 0.082)))
        gd.text((cx, cy - S * 0.095), "LISTENING", font=font, fill=bloom_col, anchor="mm")
        fd.text((cx, cy - S * 0.095), "LISTENING", font=font, fill=text_col, anchor="mm")
        bar_y = cy + S * 0.075
        bar_w = S * 0.040
        gap = S * 0.068
        for i in range(5):
            bx = cx + (i - 2) * gap
            bh = S * (0.028 + abs(math.sin(t * 2.9 + i * 0.85)) * 0.082)
            rect = [bx - bar_w / 2, bar_y - bh, bx + bar_w / 2, bar_y + bh]
            rad = bar_w / 2
            gd.rounded_rectangle(rect, radius=rad, fill=bloom_col)
            col = (210, 255, 245, 255) if i == 2 else (0, 245, 185, 255)
            fd.rounded_rectangle(rect, radius=rad, fill=col)

    elif st == "THINKING":
        # Crisp glowing cyan THINKING text + 3 smooth pulsing OLED dots
        text_col = (165, 243, 252, 255)
        bloom_col = (0, 217, 255, 200)
        font = _get_oled_font(int(round(S * 0.085)))
        gd.text((cx, cy - S * 0.095), "THINKING", font=font, fill=bloom_col, anchor="mm")
        fd.text((cx, cy - S * 0.095), "THINKING", font=font, fill=text_col, anchor="mm")
        dot_y = cy + S * 0.082
        gap = S * 0.115
        for i in range(3):
            dx = cx + (i - 1) * gap
            wave = (math.sin(t * 3.1 - i * 1.15) + 1.0) / 2.0
            dr = S * (0.026 + wave * 0.017)
            dy = dot_y - wave * (S * 0.022)
            gd.ellipse([dx - dr * 1.25, dy - dr * 1.25, dx + dr * 1.25, dy + dr * 1.25], fill=(0, 217, 255, int(110 + 120 * wave)))
            col = (224, 248, 255, 255) if wave > 0.65 else (56, 189, 248, 225)
            fd.ellipse([dx - dr, dy - dr, dx + dr, dy + dr], fill=col)

    elif st == "SPEAKING":
        # 7 smooth glowing center-out cyan/ice-white audio waveform bars
        bar_w = S * 0.042
        gap = S * 0.068
        for i in range(7):
            bx = cx + (i - 3) * gap
            env = 1.0 - abs(i - 3) * 0.15
            bh = S * (0.032 + abs(math.sin(t * 3.6 + i * 0.78)) * 0.155 * env)
            rect = [bx - bar_w / 2, cy - bh, bx + bar_w / 2, cy + bh]
            rad = bar_w / 2
            gd.rounded_rectangle(rect, radius=rad, fill=(56, 189, 248, 210))
            col = (230, 248, 255, 255) if i in (2, 3, 4) else (56, 189, 248, 255)
            fd.rounded_rectangle(rect, radius=rad, fill=col)

    else:
        # IDLE / standby: real expressive glossy cyan OLED desk-bot eyes with smooth blink + subtle glance
        glance_cycle = math.sin(t * 0.28)
        if glance_cycle > 0.65:
            gx = S * 0.038
        elif glance_cycle < -0.65:
            gx = -S * 0.038
        else:
            gx = 0.0
        gy = math.sin(t * 0.45) * (S * 0.010)

        # Smooth blink curve every ~3.9s
        blink_p = (t * 0.42) % 3.9
        if blink_p > 3.65:
            # Smooth close & reopen sine curve (1.0 open -> 0.10 slit -> 1.0 open)
            bp = (blink_p - 3.65) / 0.25
            open_k = max(0.10, abs(math.cos(bp * math.pi)))
        else:
            open_k = 1.0

        eye_w = S * 0.145
        eye_h = S * 0.195 * open_k
        eye_sep = screen_w * 0.295
        rad = min(eye_w, eye_h) * 0.44

        for sign in (-1.0, 1.0):
            ex = cx + sign * eye_sep + gx
            ey = cy + gy
            rect = [ex - eye_w / 2, ey - eye_h / 2, ex + eye_w / 2, ey + eye_h / 2]
            gd.rounded_rectangle(rect, radius=rad, fill=(0, 217, 255, 225))
            fd.rounded_rectangle(rect, radius=rad, fill=(34, 211, 238, 255))
            # Subtle glossy ice-white inner eye shine when open
            if open_k > 0.45:
                in_rect = [
                    ex - eye_w * 0.34,
                    ey - eye_h * 0.34,
                    ex + eye_w * 0.34,
                    ey + eye_h * 0.34,
                ]
                fd.rounded_rectangle(in_rect, radius=rad * 0.65, fill=(140, 240, 255, 255))
                sx = ex - eye_w * 0.18
                sy = ey - eye_h * 0.22
                sr = S * 0.022
                fd.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(235, 252, 255, 240))

    # Real OLED bloom layer behind crisp foreground shapes
    glow_blur = glow.filter(ImageFilter.GaussianBlur(radius=S * 0.028))
    screen_layer = Image.alpha_composite(glow_blur, fg)
    comp = Image.alpha_composite(base_bot_rgba, screen_layer)
    bg_im = Image.new("RGBA", (S, S), (*bg_rgb, 255))
    return Image.alpha_composite(bg_im, comp).convert("RGB").resize((size, size), Image.Resampling.LANCZOS)




_VISOR_STATIC_CACHE: Dict[tuple[int, int, int, int], tuple[object, object]] = {}


def _build_visor_chassis(W: int, H: int, bg_rgb: tuple[int, int, int], ss: int):
    """Build and cache the realistic metallic bezel + curved obsidian glass dome."""
    from PIL import Image, ImageDraw, ImageFilter

    key = (W, H, bg_rgb[0] * 65536 + bg_rgb[1] * 256 + bg_rgb[2], ss)
    cached = _VISOR_STATIC_CACHE.get(key)
    if cached is not None:
        return cached

    cx, cy = W // 2, int(H * 0.50)
    vw = int(W * 0.80)
    vh = int(H * 0.54)
    vx0, vy0 = cx - vw // 2, cy - vh // 2
    vx1, vy1 = cx + vw // 2, cy + vh // 2
    vr = int(vh * 0.43)

    # 1. Realistic outer metallic anodized chassis gradient (top-lit gunmetal)
    base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # Soft drop shadow underneath
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shd = ImageDraw.Draw(sh)
    shd.rounded_rectangle(
        (vx0 + int(2 * ss), vy0 + int(8 * ss), vx1 - int(2 * ss), vy1 + int(10 * ss)),
        radius=vr,
        fill=(0, 0, 0, 145),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(radius=7 * ss))
    base = Image.alpha_composite(base, sh)

    # Outer bezel gradient mask
    bezel_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(bezel_mask).rounded_rectangle((vx0, vy0, vx1, vy1), radius=vr, fill=255)
    bezel_grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bgd = ImageDraw.Draw(bezel_grad)
    span = max(1, vy1 - vy0)
    for y in range(vy0, vy1 + 1):
        p = (y - vy0) / span
        # Bright metallic top sheen -> dark gunmetal mid -> subtle rim bounce at bottom
        if p < 0.25:
            k = 1.0 - p / 0.25
            r = int(28 + 38 * k)
            g = int(34 + 44 * k)
            b = int(44 + 54 * k)
        elif p > 0.82:
            k = (p - 0.82) / 0.18
            r = int(16 + 18 * k)
            g = int(20 + 22 * k)
            b = int(28 + 26 * k)
        else:
            r, g, b = 18, 22, 30
        bgd.line((vx0, y, vx1, y), fill=(r, g, b, 255))
    bezel_grad.putalpha(bezel_mask)
    base = Image.alpha_composite(base, bezel_grad)

    # 2. Inner deep curved obsidian glass screen
    inset = max(4, int(6.5 * ss))
    sx0, sy0, sx1, sy1 = vx0 + inset, vy0 + inset, vx1 - inset, vy1 - inset
    sr = max(10, vr - inset)
    screen_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(screen_mask).rounded_rectangle((sx0, sy0, sx1, sy1), radius=sr, fill=255)

    screen = Image.new("RGBA", (W, H), (2, 4, 8, 255))
    sd = ImageDraw.Draw(screen)
    # Soft vertical glass depth gradient
    sspan = max(1, sy1 - sy0)
    for y in range(sy0, sy1 + 1):
        p = (y - sy0) / sspan
        depth = math.sin(p * math.pi)
        sd.line(
            (sx0, y, sx1, y),
            fill=(int(2 + 6 * depth), int(4 + 9 * depth), int(7 + 14 * depth), 255),
        )

    # 3. Curved top glass specular reflection (soft realistic sheen)
    spec = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    spd = ImageDraw.Draw(spec)
    rx0, rx1 = sx0 + int(vw * 0.08), sx1 - int(vw * 0.08)
    ry0, ry1 = sy0 + int(vh * 0.03), sy0 + int(vh * 0.30)
    spd.pieslice((rx0, ry0 - int(vh * 0.08), rx1, ry1 + int(vh * 0.04)), start=180, end=360, fill=(210, 235, 255, 36))
    # Crisp thin upper glass curve highlight line
    spd.arc(
        (sx0 + int(vw * 0.12), sy0 + int(vh * 0.02), sx1 - int(vw * 0.12), sy0 + int(vh * 0.28)),
        start=195,
        end=345,
        fill=(235, 248, 255, 92),
        width=max(2, int(2.0 * ss)),
    )
    # Subtle bottom inner glass bounce reflection
    spd.arc(
        (sx0 + int(vw * 0.18), sy1 - int(vh * 0.22), sx1 - int(vw * 0.18), sy1 - int(vh * 0.02)),
        start=20,
        end=160,
        fill=(140, 210, 255, 38),
        width=max(1, int(1.6 * ss)),
    )
    spec = spec.filter(ImageFilter.GaussianBlur(radius=1.8 * ss))
    screen = Image.alpha_composite(screen, spec)

    # 4. Very subtle micro-OLED scanlines clipped inside screen
    scan = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    scd = ImageDraw.Draw(scan)
    step = max(3, int(3.0 * ss))
    for y in range(sy0, sy1, step):
        scd.line((sx0, y, sx1, y), fill=(0, 0, 0, 28), width=1)
    screen = Image.alpha_composite(screen, scan)

    screen.putalpha(screen_mask)
    base = Image.alpha_composite(base, screen)

    # Crisp thin outer chamfer highlight
    ImageDraw.Draw(base).rounded_rectangle(
        (vx0 + 1, vy0 + 1, vx1 - 1, vy1 - 1),
        radius=vr,
        outline=(200, 220, 245, 52),
        width=max(1, int(1.2 * ss)),
    )

    if len(_VISOR_STATIC_CACHE) > 8:
        _VISOR_STATIC_CACHE.clear()
    _VISOR_STATIC_CACHE[key] = (base, screen_mask)
    return base, screen_mask


def _render_visor_frame(
    size: int,
    state: str,
    t: float,
    bg_rgb: tuple[int, int, int] = (1, 2, 3),
):
    """Render a realistic pure-code Expressive Mini Bot Face (OLED Visor) frame.

    Uses a cached metallic bezel + curved obsidian glass dome with live
    multi-pass bloom OLED eyes, natural blinking, gaze drift, and state-specific
    expressions: IDLE, LISTENING, THINKING, SPEAKING, ERROR.
    """
    from PIL import Image, ImageDraw, ImageFilter

    ss = 2  # 2x supersampling for silky anti-aliased edges
    W = max(120, int(size)) * ss
    H = W
    st = (state or "IDLE").upper()
    outer_hex, _inner_hex, accent_hex = STATE_COLORS.get(st, STATE_COLORS["IDLE"])
    outer_c = _hex_to_rgb(outer_hex)
    accent_c = _hex_to_rgb(accent_hex)
    hot_c = (
        min(255, accent_c[0] + 75),
        min(255, accent_c[1] + 55),
        min(255, accent_c[2] + 45),
    )

    chassis, screen_mask = _build_visor_chassis(W, H, bg_rgb, ss)
    cx, cy = W // 2, int(H * 0.50)
    vw = int(W * 0.80)
    vh = int(H * 0.54)
    vx0, vy0 = cx - vw // 2, cy - vh // 2
    vx1, vy1 = cx + vw // 2, cy + vh // 2
    vr = int(vh * 0.43)

    img = Image.new("RGBA", (W, H), (*bg_rgb, 255))

    # 1. Soft state-colored outer ambient rim halo
    pulse = 0.72 + 0.28 * math.sin(t * (3.6 if st in {"LISTENING", "SPEAKING"} else 1.8))
    rim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    pad = int(4 * ss)
    rd.rounded_rectangle(
        (vx0 - pad, vy0 - pad, vx1 + pad, vy1 + pad),
        radius=vr + pad,
        outline=(*outer_c, int(130 * pulse)),
        width=int(3.5 * ss),
    )
    rim = rim.filter(ImageFilter.GaussianBlur(radius=6.5 * ss))
    img = Image.alpha_composite(img, rim)

    # 2. Composite cached realistic glass chassis
    bob_px = int(math.sin(t * 1.4) * (2.2 * ss))
    img.alpha_composite(chassis, (0, bob_px))

    # Subtle crisp colored inner bezel accent line
    accent_rim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    inset = max(4, int(6.5 * ss))
    ImageDraw.Draw(accent_rim).rounded_rectangle(
        (vx0 + inset, vy0 + inset + bob_px, vx1 - inset, vy1 - inset + bob_px),
        radius=max(10, vr - inset),
        outline=(*outer_c, int(115 * pulse)),
        width=max(1, int(1.6 * ss)),
    )
    img = Image.alpha_composite(img, accent_rim)

    # 3. Expressive OLED eyes + mouth
    face = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(face)
    fcy = cy + bob_px

    eye_sep = int(vw * 0.215)
    base_ey = fcy - int(vh * 0.05)
    eye_w = int(vw * 0.175)
    eye_h = int(vh * 0.275)

    blink_phase = t % 4.2
    blink = 0.14 if (st in {"IDLE", "LISTENING"} and 3.92 <= blink_phase <= 4.08) else 1.0

    if st == "IDLE":
        gx = int(math.sin(t * 0.7) * 5 * ss)
        gy = int(math.cos(t * 0.5) * 2 * ss)
    elif st == "THINKING":
        gx = int(math.sin(t * 2.2) * 11 * ss)
        gy = -int(5 * ss)
    elif st == "LISTENING":
        gx = 0
        gy = -int(2 * ss)
        eye_h = int(eye_h * 1.15)
        eye_w = int(eye_w * 1.07)
    else:
        gx, gy = 0, 0

    eh = max(int(3 * ss), int(eye_h * blink))
    eye_r = max(int(3 * ss), min(eh // 2, int(eye_w * 0.44)))

    for side in (-1, 1):
        ex = cx + side * eye_sep + gx
        ey = base_ey + gy
        if st == "ERROR":
            ew2 = eye_w // 2
            fd.line(
                (ex - ew2, ey - side * int(4.5 * ss), ex + ew2, ey + side * int(4.5 * ss)),
                fill=(*outer_c, 255),
                width=max(3, int(6.5 * ss)),
            )
        elif st == "SPEAKING":
            ew2 = eye_w // 2
            bounce = int(abs(math.sin(t * 7.0)) * 3 * ss)
            fd.rounded_rectangle(
                (ex - ew2, ey - int(eh * 0.36) - bounce, ex + ew2, ey + int(eh * 0.34) - bounce),
                radius=eye_r,
                fill=(*accent_c, 255),
            )
            fd.rounded_rectangle(
                (ex - ew2 + int(3 * ss), ey - int(eh * 0.24) - bounce, ex + ew2 - int(3 * ss), ey + int(eh * 0.14) - bounce),
                radius=max(2, eye_r - 2),
                fill=(*hot_c, 235),
            )
            fd.ellipse(
                (ex - ew2 + int(1 * ss), ey + int(eh * 0.08) - bounce, ex + ew2 - int(1 * ss), ey + int(eh * 0.78) - bounce),
                fill=(2, 4, 8, 255),
            )
        else:
            fd.rounded_rectangle(
                (ex - eye_w // 2, ey - eh // 2, ex + eye_w // 2, ey + eh // 2),
                radius=eye_r,
                fill=(*accent_c, 255),
            )
            if blink > 0.45:
                # Hot bright OLED inner core
                pad_in = max(2, int(3.2 * ss))
                fd.rounded_rectangle(
                    (ex - eye_w // 2 + pad_in, ey - eh // 2 + pad_in, ex + eye_w // 2 - pad_in, ey + eh // 2 - pad_in),
                    radius=max(2, eye_r - pad_in),
                    fill=(*hot_c, 225),
                )
                # Subtle curved glossy eye highlight
                sp = max(2, int(3.4 * ss))
                fd.ellipse(
                    (ex - eye_w // 4 - sp, ey - eh // 4 - sp, ex - eye_w // 4 + sp, ey - eh // 4 + sp),
                    fill=(255, 255, 255, 240),
                )

    # 4. State-specific glowing mouth / indicator
    my = fcy + int(vh * 0.24)
    if st == "IDLE":
        mw = int(vw * 0.14)
        mh = int(vh * 0.10)
        fd.arc((cx - mw // 2, my - mh // 2, cx + mw // 2, my + mh // 2), start=20, end=160, fill=(*hot_c, 225), width=max(2, int(2.6 * ss)))
    elif st == "LISTENING":
        pr = int((4.8 + 2.2 * math.sin(t * 6.0)) * ss)
        fd.ellipse((cx - pr, my - pr, cx + pr, my + pr), fill=(*hot_c, 255))
    elif st == "THINKING":
        for idx, offset in enumerate((-1, 0, 1)):
            dot_phase = (math.sin(t * 5.0 - idx * 0.9) + 1.0) * 0.5
            dr = int((3.0 + 2.2 * dot_phase) * ss)
            dx = cx + offset * int(14 * ss)
            alpha = int(125 + 130 * dot_phase)
            fd.ellipse((dx - dr, my - dr, dx + dr, my + dr), fill=(*hot_c, alpha))
    elif st == "SPEAKING":
        for idx in range(-2, 3):
            wave = abs(math.sin(t * 10.0 + idx * 0.9))
            bh = max(int(3 * ss), int((4 + 11 * wave) * ss))
            bw = max(2, int(3.4 * ss))
            bx = cx + idx * int(8.5 * ss)
            fd.rounded_rectangle((bx - bw // 2, my - bh // 2, bx + bw // 2, my + bh // 2), radius=bw // 2, fill=(*hot_c, 255))
    elif st == "ERROR":
        mw = int(vw * 0.13)
        fd.line((cx - mw // 2, my, cx + mw // 2, my), fill=(*outer_c, 235), width=max(2, int(3.0 * ss)))

    # Multi-pass OLED bloom clipped neatly inside the glass screen
    wide_bloom = face.filter(ImageFilter.GaussianBlur(radius=9.5 * ss))
    tight_bloom = face.filter(ImageFilter.GaussianBlur(radius=3.5 * ss))
    oled_layer = Image.alpha_composite(wide_bloom, tight_bloom)
    oled_layer = Image.alpha_composite(oled_layer, face)

    # Shift mask with hover bob so glow never leaks past the glass bezel
    shifted_mask = Image.new("L", (W, H), 0)
    shifted_mask.paste(screen_mask, (0, bob_px))
    clipped = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    clipped.paste(oled_layer, (0, 0), shifted_mask)
    img = Image.alpha_composite(img, clipped)

    return img.resize((size, size), Image.Resampling.LANCZOS)

class FloatingHUD:
    """Voice-first always-on-top holographic orb with Quick Command Bar & position persistence."""

    def __init__(
        self,
        enabled: bool = True,
        on_toggle_listen: Optional[Callable[[], None]] = None,
        on_open_dashboard: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_submit_command: Optional[Callable[[str], str]] = None,
        state_path: Optional[Path] = None,
    ):
        self.enabled = enabled
        self.on_toggle_listen = on_toggle_listen
        self.on_open_dashboard = on_open_dashboard
        self.on_open_settings = on_open_settings
        self.on_quit = on_quit
        self.on_submit_command = on_submit_command
        self.state_path = Path(state_path) if state_path else None
        self.state = "IDLE"
        self.voice_status: Dict[str, str] = {"state": "disabled", "detail": ""}
        self.available = False
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._toast_queue: "queue.Queue[str]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._running = False
        self._root = None
        self._compact = False
        self._saved_pos = self._load_position()

    def _load_position(self) -> Optional[tuple[int, int]]:
        """Load last saved orb (x, y) coordinates from disk if available."""
        if not self.state_path or not self.state_path.exists():
            return None
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("x"), int) and isinstance(raw.get("y"), int):
                return (int(raw["x"]), int(raw["y"]))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
        return None

    def _save_position(self, x: int, y: int) -> None:
        """Persist orb (x, y) screen coordinates atomically."""
        self._saved_pos = (int(x), int(y))
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"x": int(x), "y": int(y), "compact": bool(self._compact)}, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.state_path)
        except OSError:
            pass

    @staticmethod
    def clamp_and_snap_position(
        x: int,
        y: int,
        size: int,
        screen_w: int,
        screen_h: int,
        snap_margin: int = 24,
    ) -> tuple[int, int]:
        """Clamp orb coordinates inside the display and gently snap near screen edges."""
        max_x = max(0, screen_w - size)
        max_y = max(0, screen_h - size)
        cx = max(0, min(int(x), max_x))
        cy = max(0, min(int(y), max_y))
        if cx <= snap_margin:
            cx = 12
        elif max_x - cx <= snap_margin:
            cx = max(0, max_x - 12)
        if cy <= snap_margin:
            cy = 12
        elif max_y - cy <= snap_margin:
            cy = max(0, max_y - 12)
        return (cx, cy)

    def show_toast(self, text: str) -> None:
        """Queue a short floating response/status toast beside the orb (headless-safe)."""
        clean = (text or "").strip()
        if not clean:
            return
        if self.enabled and self._running:
            self._toast_queue.put(clean[:600])

    def update_voice_status(self, state: str, detail: str = "") -> None:
        """Map detailed microphone states onto the orb animation states."""
        mapping = {
            "listening_command": "LISTENING",
            "idle_wake_wait": "IDLE",
            "disabled": "IDLE",
            "transcribing": "THINKING",
            "processing": "THINKING",
            "initializing": "THINKING",
            "speaking": "SPEAKING",
            "interrupted": "LISTENING",
            "permission_denied": "ERROR",
            "unavailable": "ERROR",
        }
        self.voice_status = {"state": state, "detail": detail}
        self.set_state(mapping.get(state, "IDLE"))

    def set_state(self, state: str) -> None:
        norm = (state or "IDLE").upper()
        if norm not in STATE_COLORS:
            norm = "IDLE"
        self.state = norm
        if self.enabled and self._running:
            self._queue.put(norm)

    def start(self, wait_timeout: float = 1.5) -> bool:
        if not self.enabled:
            return False
        if self._running and self._thread and self._thread.is_alive():
            return self.available
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.available = False
            return False
        self._ready.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_tk, name="jarvis-hud", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=wait_timeout)
        return self.available

    def stop(self) -> None:
        """Close the orb completely before another JARVIS window can start."""
        self._running = False
        self._queue.put("__QUIT__")
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if thread and not thread.is_alive():
            self._thread = None
        self._root = None
        self.available = False

    def _run_tk(self) -> None:
        try:
            import tkinter as tk

            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass
            root = tk.Tk()
            self._root = root
            root.title("JARVIS Holographic Orb")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            size = 124
            bg_key = "#010203"

            # Cross-platform transparency handling
            if sys.platform == "darwin":
                try:
                    root.wm_attributes("-transparent", True)
                    bg_key = "systemTransparent"
                except Exception:
                    pass
            else:
                root.configure(bg=bg_key)
                try:
                    root.wm_attributes("-transparentcolor", bg_key)
                except Exception as exc:
                    logging.getLogger("jarvis.hud").debug("Transparent color unsupported: %s", exc)
                    try:
                        root.attributes("-alpha", 0.92)
                    except Exception:
                        pass

            root.configure(bg=bg_key)
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            if self._saved_pos is not None:
                init_x, init_y = self.clamp_and_snap_position(
                    self._saved_pos[0], self._saved_pos[1], size, sw, sh, snap_margin=0
                )
            else:
                init_x, init_y = sw - size - 28, sh - size - 72
            root.geometry(f"{size}x{size}+{init_x}+{init_y}")

            canvas = tk.Canvas(
                root, width=size, height=size, bg=bg_key,
                highlightthickness=0, bd=0,
            )
            canvas.pack()

            drag = {"x": 0, "y": 0, "origin_x": 0, "origin_y": 0, "moved": False}
            panel_state: Dict[str, object] = {"win": None, "reply_var": None, "entry": None}
            toast_state: Dict[str, object] = {"win": None, "job": None}
            layout_state = {"expanded": False, "expand_left": False, "anchor_x": init_x, "anchor_y": init_y}
            banner_w = int(round(size * 1.08))

            bot_photo = None
            bot_sz = 112
            _img_holder: Dict[str, object] = {"photo": bot_photo}
            _pil_ok = True
            try:
                from PIL import Image, ImageDraw, ImageFilter, ImageTk  # noqa: F401
            except Exception:
                _pil_ok = False
            _click_job = {"id": None}

            def _run_callback(cb: Optional[Callable[[], None]]) -> None:
                if not cb:
                    return
                def _bg() -> None:
                    try:
                        cb()
                    except Exception:
                        logging.getLogger("jarvis.hud").exception("HUD callback failed")
                threading.Thread(target=_bg, name="jarvis-hud-action", daemon=True).start()

            def _position_beside_orb(win_w: int, win_h: int) -> tuple[int, int]:
                ox, oy = root.winfo_x(), root.winfo_y()
                cur_sz = 64 if self._compact else size
                hud_w = (cur_sz + banner_w) if layout_state["expanded"] else cur_sz
                if (ox + hud_w // 2) > sw // 2:
                    px = max(12, ox - win_w - 10)
                else:
                    px = min(sw - win_w - 12, ox + hud_w + 10)
                py = max(12, min(sh - win_h - 48, oy))
                return (px, py)

            def _close_command_bar() -> None:
                win = panel_state.get("win")
                if win is not None:
                    try:
                        win.destroy()
                    except Exception:
                        pass
                panel_state["win"] = None
                panel_state["reply_var"] = None
                panel_state["entry"] = None

            def _show_floating_toast(message: str) -> None:
                old = toast_state.get("win")
                if old is not None:
                    try:
                        old.destroy()
                    except Exception:
                        pass
                if toast_state.get("job") is not None:
                    try:
                        root.after_cancel(toast_state["job"])
                    except Exception:
                        pass
                tw = tk.Toplevel(root)
                tw.overrideredirect(True)
                tw.attributes("-topmost", True)
                tw.configure(bg="#0a1220")
                w, h = 320, 84
                tx, ty = _position_beside_orb(w, h)
                tw.geometry(f"{w}x{h}+{tx}+{ty}")
                frame = tk.Frame(tw, bg="#0a1220", highlightbackground="#00d9ff", highlightthickness=1)
                frame.pack(fill="both", expand=True)
                lbl = tk.Label(
                    frame,
                    text=message[:260],
                    bg="#0a1220",
                    fg="#e2f7ff",
                    font=("Segoe UI", 9),
                    wraplength=298,
                    justify="left",
                    padx=10,
                    pady=8,
                )
                lbl.pack(fill="both", expand=True)
                toast_state["win"] = tw

                def _dismiss() -> None:
                    if toast_state.get("win") is tw:
                        try:
                            tw.destroy()
                        except Exception:
                            pass
                        toast_state["win"] = None
                        toast_state["job"] = None

                lbl.bind("<Button-1>", lambda _e: _dismiss())
                toast_state["job"] = root.after(5500, _dismiss)

            def _toggle_command_bar() -> None:
                if panel_state.get("win") is not None:
                    _close_command_bar()
                    return
                pw = tk.Toplevel(root)
                pw.overrideredirect(True)
                pw.attributes("-topmost", True)
                pw.configure(bg="#070d18")
                w, h = 370, 210
                px, py = _position_beside_orb(w, h)
                pw.geometry(f"{w}x{h}+{px}+{py}")

                outer = tk.Frame(pw, bg="#070d18", highlightbackground="#00d9ff", highlightthickness=1)
                outer.pack(fill="both", expand=True)

                hdr = tk.Frame(outer, bg="#0b1526")
                hdr.pack(fill="x")
                tk.Label(
                    hdr, text="JARVIS Quick Command", bg="#0b1526", fg="#67e8f9",
                    font=("Segoe UI", 9, "bold"), padx=10, pady=5,
                ).pack(side="left")
                tk.Button(
                    hdr, text="✕", command=_close_command_bar, bg="#0b1526", fg="#94a3b8",
                    bd=0, activebackground="#1e293b", activeforeground="#ffffff", padx=8,
                ).pack(side="right")

                input_row = tk.Frame(outer, bg="#070d18", padx=8, pady=6)
                input_row.pack(fill="x")
                entry = tk.Entry(
                    input_row, bg="#0f1b2e", fg="#f0f9ff", insertbackground="#00e5ff",
                    relief="flat", font=("Segoe UI", 10),
                )
                entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))

                reply_var = tk.StringVar(value="Type any command in English / Hindi / Hinglish...")

                def _submit(_event=None) -> None:
                    cmd = entry.get().strip()
                    if not cmd:
                        return
                    entry.delete(0, "end")
                    reply_var.set("Thinking...")
                    if not self.on_submit_command:
                        reply_var.set("Command handler is not attached.")
                        return

                    def _worker() -> None:
                        try:
                            out = str(self.on_submit_command(cmd) or "Done.")
                        except Exception as exc:
                            out = f"Error: {exc}"
                        try:
                            root.after(0, lambda: reply_var.set(out[:480]))
                        except Exception:
                            pass

                    threading.Thread(target=_worker, name="jarvis-hud-cmd", daemon=True).start()

                tk.Button(
                    input_row, text="Send", command=_submit, bg="#0284c7", fg="#ffffff",
                    relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=3,
                ).pack(side="right")

                # Quick-action pill bar
                pills = tk.Frame(outer, bg="#070d18", padx=8, pady=2)
                pills.pack(fill="x")
                for label, action in (
                    ("Mic", lambda: _run_callback(self.on_toggle_listen)),
                    ("Dashboard", lambda: _run_callback(self.on_open_dashboard)),
                    ("Skills", lambda: (entry.delete(0, "end"), entry.insert(0, "/skills"), _submit())),
                    ("Memory", lambda: (entry.delete(0, "end"), entry.insert(0, "/memory"), _submit())),
                    ("Todos", lambda: (entry.delete(0, "end"), entry.insert(0, "/todos"), _submit())),
                ):
                    tk.Button(
                        pills, text=label, command=action, bg="#102038", fg="#7dd3fc",
                        relief="flat", font=("Segoe UI", 8), padx=7, pady=2,
                        activebackground="#1d3557", activeforeground="#ffffff",
                    ).pack(side="left", padx=(0, 4))

                reply_lbl = tk.Label(
                    outer, textvariable=reply_var, bg="#070d18", fg="#cbd5e1",
                    font=("Segoe UI", 9), wraplength=346, justify="left", anchor="nw",
                    padx=10, pady=6,
                )
                reply_lbl.pack(fill="both", expand=True)

                entry.bind("<Return>", _submit)
                pw.bind("<Escape>", lambda _e: _close_command_bar())
                entry.focus_force()
                panel_state["win"] = pw
                panel_state["reply_var"] = reply_var
                panel_state["entry"] = entry

            def _toggle_compact() -> None:
                cur_x, cur_y = root.winfo_x(), root.winfo_y()
                if layout_state["expanded"] and layout_state["expand_left"]:
                    cur_x += banner_w
                layout_state["expanded"] = False
                self._compact = not self._compact
                new_sz = 64 if self._compact else size
                canvas.config(width=new_sz, height=new_sz)
                nx, ny = self.clamp_and_snap_position(cur_x, cur_y, new_sz, sw, sh)
                root.geometry(f"{new_sz}x{new_sz}+{nx}+{ny}")
                self._save_position(nx, ny)

            # Right-click context menu
            menu = tk.Menu(root, tearoff=0, bg="#0b1526", fg="#e2f7ff", activebackground="#0284c7", activeforeground="#ffffff")
            menu.add_command(label="Quick Ask (Command Bar)", command=_toggle_command_bar)
            menu.add_command(label="Toggle Voice Listening", command=lambda: _run_callback(self.on_toggle_listen))
            menu.add_command(label="Open Dashboard & Settings", command=lambda: _run_callback(self.on_open_dashboard or self.on_open_settings))
            menu.add_command(label="Compact / Full Orb", command=_toggle_compact)
            menu.add_separator()
            menu.add_command(label="Quit JARVIS", command=lambda: _run_callback(self.on_quit))

            def on_right_click(event):
                try:
                    menu.tk_popup(event.x_root, event.y_root)
                finally:
                    menu.grab_release()

            def on_press(event):
                drag["x"], drag["y"] = event.x, event.y
                drag["origin_x"], drag["origin_y"] = root.winfo_x(), root.winfo_y()
                drag["moved"] = False

            def on_motion(event):
                dx = event.x - drag["x"]
                dy = event.y - drag["y"]
                if abs(dx) > 4 or abs(dy) > 4:
                    drag["moved"] = True
                if drag["moved"]:
                    root.geometry(f"+{drag['origin_x'] + dx}+{drag['origin_y'] + dy}")

            def on_release(_event):
                if drag["moved"]:
                    drag["moved"] = False
                    cur_sz = 64 if self._compact else size
                    hud_w = (cur_sz + banner_w) if layout_state["expanded"] else cur_sz
                    nx = max(8, min(sw - hud_w - 8, root.winfo_x()))
                    ny = max(8, min(sh - cur_sz - 40, root.winfo_y()))
                    if not layout_state["expanded"]:
                        nx, ny = self.clamp_and_snap_position(nx, ny, cur_sz, sw, sh)
                    root.geometry(f"+{nx}+{ny}")
                    save_x = (nx + banner_w) if (layout_state["expanded"] and layout_state["expand_left"]) else nx
                    self._save_position(save_x, ny)
                    return
                if _click_job["id"] is not None:
                    try:
                        root.after_cancel(_click_job["id"])
                    except Exception:
                        pass
                    _click_job["id"] = None
                def _fire_single():
                    _click_job["id"] = None
                    _run_callback(self.on_toggle_listen)
                _click_job["id"] = root.after(220, _fire_single)

            def on_double_click(_event):
                if _click_job["id"] is not None:
                    try:
                        root.after_cancel(_click_job["id"])
                    except Exception:
                        pass
                    _click_job["id"] = None
                _toggle_command_bar()

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_motion)
            canvas.bind("<ButtonRelease-1>", on_release)
            canvas.bind("<Double-Button-1>", on_double_click)
            canvas.bind("<Button-3>", on_right_click)
            canvas.bind("<Button-2>", lambda _e: _toggle_command_bar())

            self.available = True
            self._ready.set()
            phase = {"t": 0.0}

            def animate():
                if not self._running:
                    _close_command_bar()
                    root.destroy()
                    return
                while True:
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if item == "__QUIT__":
                        _close_command_bar()
                        root.destroy()
                        return
                    self.state = item

                while True:
                    try:
                        toast_msg = self._toast_queue.get_nowait()
                    except queue.Empty:
                        break
                    _show_floating_toast(toast_msg)

                if drag["moved"]:
                    root.after(24, animate)
                    return

                cur_sz = 64 if self._compact else size
                render_sz = 56 if self._compact else bot_sz
                want_expanded = (not self._compact) and _pil_ok and (self.state in {"LISTENING", "THINKING", "SPEAKING"})

                if want_expanded != layout_state["expanded"]:
                    cur_x, cur_y = root.winfo_x(), root.winfo_y()
                    if want_expanded:
                        layout_state["anchor_x"] = cur_x
                        layout_state["anchor_y"] = cur_y
                        exp_left = (cur_x + cur_sz // 2) > (sw // 2)
                        layout_state["expand_left"] = exp_left
                        new_w = cur_sz + banner_w
                        new_x = max(8, cur_x - banner_w) if exp_left else min(sw - new_w - 8, cur_x)
                        canvas.config(width=new_w, height=cur_sz)
                        root.geometry(f"{new_w}x{cur_sz}+{new_x}+{cur_y}")
                    else:
                        ax = cur_x + banner_w if layout_state["expand_left"] else cur_x
                        ax, ay = self.clamp_and_snap_position(ax, cur_y, cur_sz, sw, sh, snap_margin=0)
                        canvas.config(width=cur_sz, height=cur_sz)
                        root.geometry(f"{cur_sz}x{cur_sz}+{ax}+{ay}")
                    layout_state["expanded"] = want_expanded

                win_w = (cur_sz + banner_w) if layout_state["expanded"] else cur_sz
                cx = win_w / 2.0
                cy = cur_sz / 2.0

                speed = 0.05 if self.state == "IDLE" else (0.13 if self.state in {"LISTENING", "SPEAKING"} else 0.16)
                phase["t"] += speed
                t = phase["t"]
                pulse = (math.sin(t * 2.2) + 1.0) * 0.5
                outer_c, inner_c, accent_c = STATE_COLORS.get(self.state, STATE_COLORS["IDLE"])

                canvas.delete("all")

                if _pil_ok:
                    try:
                        from PIL import ImageTk
                        if layout_state["expanded"]:
                            frame = _render_hud_banner_pil(
                                cur_sz,
                                banner_w,
                                t,
                                pulse,
                                outer_c,
                                inner_c,
                                accent_c,
                                bg_key if bg_key.startswith("#") else "#010203",
                                self.state,
                                expand_left=bool(layout_state["expand_left"]),
                            )
                        else:
                            frame = _render_orb_pil(
                                render_sz,
                                t,
                                pulse,
                                outer_c,
                                inner_c,
                                accent_c,
                                bg_key if bg_key.startswith("#") else "#010203",
                                self.state,
                            )
                        live_photo = ImageTk.PhotoImage(frame)
                        _img_holder["photo"] = live_photo
                        canvas.create_image(cx, cy, image=live_photo, anchor="center")
                    except Exception as exc:
                        logging.getLogger("jarvis.hud").debug("Orb PIL render failed: %s", exc)
                        r = (cur_sz * 0.34) + pulse * 2.0
                        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=outer_c, width=2.5)
                else:
                    # Matching pure-Tk Marvel JARVIS holographic orb (consistent before & after Pillow install)
                    scale = render_sz / 96.0
                    halo_r = (30 + pulse * (2.6 if self.state in {"LISTENING", "SPEAKING"} else 1.4)) * scale
                    canvas.create_oval(cx - halo_r - 5 * scale, cy - halo_r - 5 * scale, cx + halo_r + 5 * scale, cy + halo_r + 5 * scale, outline=outer_c, width=1.4)
                    canvas.create_oval(cx - halo_r - 1.5 * scale, cy - halo_r - 1.5 * scale, cx + halo_r + 1.5 * scale, cy + halo_r + 1.5 * scale, outline=outer_c, width=2.0)
                    angle = (t * (145 if self.state == "THINKING" else 68)) % 360
                    canvas.create_arc(cx - 34 * scale, cy - 15 * scale, cx + 34 * scale, cy + 15 * scale, start=angle, extent=148, style="arc", outline=outer_c, width=2.0)
                    canvas.create_arc(cx - 34 * scale, cy - 15 * scale, cx + 34 * scale, cy + 15 * scale, start=angle + 180, extent=112, style="arc", outline=accent_c, width=1.6)
                    globe_r = (21 + pulse * 1.0) * scale
                    canvas.create_oval(cx - globe_r, cy - globe_r, cx + globe_r, cy + globe_r, outline=outer_c, width=1.5)
                    core_r = (9.5 + pulse * (1.8 if self.state == "SPEAKING" else 0.9)) * scale
                    canvas.create_oval(cx - core_r, cy - core_r, cx + core_r, cy + core_r, fill=inner_c, outline=outer_c, width=1.8)
                    cr = 4.2 * scale
                    canvas.create_oval(cx - cr, cy - cr, cx + cr, cy + cr, fill="#ecfeff", outline="")
                    for i in range(6):
                        a = t * 1.45 + i * (math.tau / 6)
                        orbit = (27 + 2.0 * math.sin(t + i)) * scale
                        px = cx + math.cos(a) * orbit
                        py = cy + math.sin(a) * orbit * 0.56
                        dot = (2.1 if i % 2 == 0 else 1.4) * scale
                        canvas.create_oval(px - dot, py - dot, px + dot, py + dot, fill=accent_c if i % 2 == 0 else outer_c, outline="")

                root.after(55, animate)

            animate()
            root.mainloop()
        except Exception:
            logging.getLogger("jarvis.hud").exception("FloatingHUD failed to start")
            self.available = False
            self._ready.set()
