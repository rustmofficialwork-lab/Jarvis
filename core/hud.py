"""Movable cross-platform holographic floating orb for JARVIS v5."""
from __future__ import annotations

import logging
import math
import queue
import sys
import threading
from typing import Callable, Dict, Optional


STATE_COLORS: Dict[str, tuple[str, str, str]] = {
    # (outer glow, inner core, accent highlight)
    "IDLE": ("#00d9ff", "#074b72", "#67e8f9"),
    "LISTENING": ("#00ffb8", "#065f46", "#99f6e4"),
    "THINKING": ("#00e5ff", "#083344", "#a5f3fc"),
    "SPEAKING": ("#38bdf8", "#0c4a6e", "#bae6fd"),
    "ERROR": ("#38bdf8", "#0c4a6e", "#7dd3fc"),
}




def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _render_orb_pil(size: int, t: float, pulse: float, outer_c: str, inner_c: str, accent_c: str, bg_key: str, state: str):
    """Render a crisp 4x-supersampled anti-aliased holographic cyan orb via Pillow."""
    from PIL import Image, ImageDraw, ImageFilter

    scale = 4 * (size / 96.0)
    S = int(round(96 * scale))
    cx = S / 2.0
    cy = S / 2.0
    o_rgb = _hex_to_rgb(outer_c)
    i_rgb = _hex_to_rgb(inner_c)
    a_rgb = _hex_to_rgb(accent_c)
    bg_rgb = _hex_to_rgb(bg_key)

    base = Image.new("RGBA", (S, S), (*bg_rgb, 255))
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)

    # Soft outer ambient glow
    halo_r = (30 + pulse * (2.6 if state in {"LISTENING", "SPEAKING"} else 1.4)) * scale
    for mult, alpha in ((1.18, 45), (1.02, 75), (0.82, 110)):
        rr = halo_r * mult
        gdraw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(*o_rgb, alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=6 * scale))
    base = Image.alpha_composite(base, glow)
    draw = ImageDraw.Draw(base)

    # Crisp outer rings + expanding ripple wave during active LISTENING
    for pad, width, alpha in ((6.0, 1.4, 150), (2.0, 2.0, 230)):
        rr = halo_r + pad * scale
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(*o_rgb, alpha), width=max(1, int(width * scale)))
    if state == "LISTENING":
        wave = (t * 0.7) % 1.0
        wr = (24 + wave * 20) * scale
        wa = int(200 * (1.0 - wave))
        draw.ellipse([cx - wr, cy - wr, cx + wr, cy + wr], outline=(*a_rgb, wa), width=max(1, int(1.8 * scale)))

    # Smooth counter-rotating orbital arcs
    angle = (t * (145 if state == "THINKING" else 68)) % 360
    draw.arc([cx - 34 * scale, cy - 15 * scale, cx + 34 * scale, cy + 15 * scale], start=angle, end=angle + 148, fill=(*o_rgb, 240), width=int(2.2 * scale))
    draw.arc([cx - 34 * scale, cy - 15 * scale, cx + 34 * scale, cy + 15 * scale], start=angle + 180, end=angle + 292, fill=(*a_rgb, 235), width=int(1.8 * scale))
    draw.arc([cx - 25 * scale, cy - 29 * scale, cx + 25 * scale, cy + 29 * scale], start=(-angle * 0.75) % 360, end=((-angle * 0.75) % 360) + 112, fill=(*i_rgb, 220), width=int(1.8 * scale))

    # Inner globe ring
    globe_r = (21 + pulse * 1.0) * scale
    draw.ellipse([cx - globe_r, cy - globe_r, cx + globe_r, cy + globe_r], outline=(*o_rgb, 210), width=int(1.6 * scale))

    # Glowing central core
    core_r = (9.5 + pulse * (1.8 if state == "SPEAKING" else 0.9)) * scale
    draw.ellipse([cx - core_r - 3 * scale, cy - core_r - 3 * scale, cx + core_r + 3 * scale, cy + core_r + 3 * scale], outline=(*o_rgb, 180), width=int(1.4 * scale))
    draw.ellipse([cx - core_r, cy - core_r, cx + core_r, cy + core_r], fill=(*i_rgb, 255), outline=(*o_rgb, 255), width=int(1.8 * scale))
    cr = 4.2 * scale
    draw.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=(236, 254, 255, 255))

    # Crisp orbiting particles
    for i in range(6):
        a = t * 1.45 + i * (math.tau / 6)
        orbit = (27 + 2.0 * math.sin(t + i)) * scale
        px = cx + math.cos(a) * orbit
        py = cy + math.sin(a) * orbit * 0.56
        dot = (2.1 if i % 2 == 0 else 1.4) * scale
        col = (*a_rgb, 255) if i % 2 == 0 else (*o_rgb, 240)
        draw.ellipse([px - dot, py - dot, px + dot, py + dot], fill=col)

    # Downsample with LANCZOS for silky-smooth anti-aliasing
    return base.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)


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


class FloatingHUD:
    """Voice-first always-on-top holographic orb with minimal futuristic controls."""

    def __init__(
        self,
        enabled: bool = True,
        on_toggle_listen: Optional[Callable[[], None]] = None,
        on_open_dashboard: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
    ):
        self.enabled = enabled
        self.on_toggle_listen = on_toggle_listen
        self.on_open_dashboard = on_open_dashboard
        self.on_open_settings = on_open_settings
        self.on_quit = on_quit
        self.state = "IDLE"
        self.voice_status: Dict[str, str] = {"state": "disabled", "detail": ""}
        self.available = False
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._running = False
        self._root = None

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
                    # Linux compositors without -transparentcolor: use subtle translucency
                    try:
                        root.attributes("-alpha", 0.92)
                    except Exception:
                        pass

            root.configure(bg=bg_key)
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{size}x{size}+{sw - size - 28}+{sh - size - 72}")

            canvas = tk.Canvas(
                root, width=size, height=size, bg=bg_key,
                highlightthickness=0, bd=0,
            )
            canvas.pack()

            drag = {"x": 0, "y": 0, "origin_x": 0, "origin_y": 0, "moved": False}
            hover = {"active": False}

            def _load_bot_image():
                root_dir = Path(__file__).resolve().parent.parent
                hd_path = root_dir / "assets" / "jarvis_bot_hd.png"
                std_path = root_dir / "assets" / "jarvis_bot.png"
                bot_sz = 112
                try:
                    from PIL import Image, ImageTk
                    src_p = hd_path if hd_path.exists() else std_path
                    if src_p.exists():
                        master = Image.open(src_p).convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
                        frame0 = _render_bot_frame(master, bot_sz, "IDLE", 0.0, _hex_to_rgb(bg_key) if bg_key.startswith("#") else (1, 2, 3))
                        return ImageTk.PhotoImage(frame0), bot_sz, master
                except Exception:
                    pass
                if std_path.exists():
                    try:
                        return tk.PhotoImage(file=str(std_path)), 124, None
                    except Exception:
                        pass
                return None, 0, None

            from pathlib import Path
            bot_photo, bot_sz, bot_master = _load_bot_image()
            _img_holder: Dict[str, object] = {"photo": bot_photo}
            _pil_ok = True  # kept for backwards test compatibility
            _pil_ok = _pil_ok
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
                    return
                # Brief 220ms debounce so double-click opens Dashboard without toggling mic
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
                _run_callback(self.on_open_dashboard or self.on_open_settings)

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_motion)
            canvas.bind("<ButtonRelease-1>", on_release)
            canvas.bind("<Double-Button-1>", on_double_click)

            self.available = True
            self._ready.set()
            phase = {"t": 0.0}
            cx = size / 2.0
            cy = size / 2.0
            base_ring_r = (bot_sz / 2.0) + 2.5 if bot_photo else 42.0

            def animate():
                if not self._running:
                    root.destroy()
                    return
                while True:
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if item == "__QUIT__":
                        root.destroy()
                        return
                    self.state = item

                # Pause heavy canvas redraws while dragging for butter-smooth movement
                if drag["moved"]:
                    root.after(24, animate)
                    return

                speed = 0.05 if self.state == "IDLE" else (0.13 if self.state in {"LISTENING", "SPEAKING"} else 0.16)
                phase["t"] += speed
                t = phase["t"]
                outer_c, _inner_c, accent_c = STATE_COLORS.get(self.state, STATE_COLORS["IDLE"])

                canvas.delete("all")

                # ZERO outer rings — silky anti-aliased glowing OLED face rendered inside the blank glass head
                if bot_master is not None:
                    try:
                        from PIL import ImageTk
                        bob_y = math.sin(t * 1.1) * 1.8
                        frame = _render_bot_frame(
                            bot_master,
                            bot_sz,
                            self.state,
                            t,
                            _hex_to_rgb(bg_key) if bg_key.startswith("#") else (1, 2, 3),
                        )
                        live_photo = ImageTk.PhotoImage(frame)
                        _img_holder["photo"] = live_photo
                        canvas.create_image(cx, cy + bob_y, image=live_photo, anchor="center")
                    except Exception:
                        canvas.create_image(cx, cy, image=bot_photo, anchor="center")
                elif bot_photo is not None:
                    bob_y = math.sin(t * 1.1) * 1.6
                    canvas.create_image(cx, cy + bob_y, image=bot_photo, anchor="center")
                else:
                    # Pure fallback if assets/jarvis_bot.png was deleted
                    r = 40 + math.sin(t * 1.6) * 2.0
                    canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=outer_c, width=2.5)
                    canvas.create_oval(cx - 24, cy - 10, cx - 8, cy - 4, fill=outer_c, outline="")
                    canvas.create_oval(cx + 8, cy - 10, cx + 24, cy - 4, fill=outer_c, outline="")

                root.after(55, animate)

            animate()
            root.mainloop()
        except Exception:
            logging.getLogger("jarvis.hud").exception("FloatingHUD failed to start")
            self.available = False
            self._ready.set()
