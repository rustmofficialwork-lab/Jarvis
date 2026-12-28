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
                except Exception:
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
                bot_sz = 104
                try:
                    from PIL import Image, ImageTk
                    src_p = hd_path if hd_path.exists() else std_path
                    if src_p.exists():
                        im = Image.open(src_p).convert("RGBA").resize((bot_sz, bot_sz), Image.Resampling.LANCZOS)
                        bg_im = Image.new("RGBA", (bot_sz, bot_sz), (1, 2, 3, 255))
                        comp = Image.alpha_composite(bg_im, im).convert("RGB")
                        return ImageTk.PhotoImage(comp), bot_sz
                except Exception:
                    pass
                if std_path.exists():
                    try:
                        return tk.PhotoImage(file=str(std_path)), 124
                    except Exception:
                        pass
                return None, 0

            from pathlib import Path
            bot_photo, bot_sz = _load_bot_image()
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

                # ZERO outer rings — all animations live strictly inside the bot's black visor screen
                if bot_photo is not None:
                    bob_y = math.sin(t * 1.1) * 1.6
                    canvas.create_image(cx, cy + bob_y, image=bot_photo, anchor="center")
                    k = bot_sz / 124.0
                    ox = cx - (bot_sz / 2.0)
                    oy = (cy + bob_y) - (bot_sz / 2.0)
                    # Exact measured eye boxes on 124x124 assets/jarvis_bot.png
                    eyes = (
                        (ox + 19 * k, oy + 53 * k, ox + 34 * k, oy + 67 * k),
                        (ox + 46 * k, oy + 53 * k, ox + 72 * k, oy + 67 * k),
                    )
                    # Seamless dark visor glass screen area covering both eyes
                    vx0, vy0, vx1, vy1 = ox + 19 * k, oy + 47 * k, ox + 75 * k, oy + 72 * k
                    vcx = (vx0 + vx1) / 2.0
                    vcy = (vy0 + vy1) / 2.0

                    def _cover_visor() -> None:
                        r = 8 * k
                        pts = [
                            vx0 + r, vy0, vx1 - r, vy0,
                            vx1, vy0, vx1, vy0 + r,
                            vx1, vy1 - r, vx1, vy1,
                            vx1 - r, vy1, vx0 + r, vy1,
                            vx0, vy1, vx0, vy1 - r,
                            vx0, vy0 + r, vx0, vy0,
                        ]
                        canvas.create_polygon(pts, smooth=True, fill="#020a0f", outline="")

                    if self.state == "LISTENING":
                        _cover_visor()
                        canvas.create_text(
                            vcx, vcy - 4.2 * k,
                            text="LISTENING",
                            fill="#00ffb8",
                            font=("Segoe UI", max(6, int(round(6.6 * k))), "bold"),
                        )
                        for i in range(5):
                            bx = vcx + (i - 2) * 5.2 * k
                            bh = (2.2 + abs(math.sin(t * 2.8 + i * 0.9)) * 4.2) * k
                            by = vcy + 5.2 * k
                            col = "#99f6e4" if i == 2 else "#00ffb8"
                            canvas.create_line(bx, by - bh, bx, by + bh, fill=col, width=max(1.5, 2.0 * k), capstyle="round")
                    elif self.state == "THINKING":
                        _cover_visor()
                        canvas.create_text(
                            vcx, vcy - 4.2 * k,
                            text="THINKING",
                            fill="#67e8f9",
                            font=("Segoe UI", max(6, int(round(6.6 * k))), "bold"),
                        )
                        active_dot = int(t * 2.2) % 3
                        for i in range(3):
                            dx = vcx + (i - 1) * 7.2 * k
                            dy = vcy + 5.0 * k + (-1.4 * k if i == active_dot else 0.0)
                            dr = (2.3 if i == active_dot else 1.7) * k
                            col = "#e0f2fe" if i == active_dot else "#0ea5e9"
                            canvas.create_oval(dx - dr, dy - dr, dx + dr, dy + dr, fill=col, outline="")
                    elif self.state == "SPEAKING":
                        _cover_visor()
                        for i in range(7):
                            bx = vcx + (i - 3) * 5.0 * k
                            env = 1.0 - (abs(i - 3) * 0.16)
                            bh = (2.2 + abs(math.sin(t * 3.4 + i * 0.85)) * 7.0 * env) * k
                            col = "#e0f2fe" if i in (2, 3, 4) else "#38bdf8"
                            canvas.create_line(bx, vcy - bh, bx, vcy + bh, fill=col, width=max(1.6, 2.3 * k), capstyle="round")
                    else:
                        # IDLE / standby: normal glowing cyan eyes with smooth natural blink
                        blink_phase = (t * 0.45) % 4.0
                        if blink_phase > 3.84:
                            for ex0, ey0, ex1, ey1 in eyes:
                                canvas.create_rectangle(ex0, ey0, ex1, ey1, fill="#02080d", outline="")
                else:
                    # Pure fallback if assets/jarvis_bot.png was deleted
                    r = 40 + math.sin(t * 1.6) * 2.0
                    canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=outer_c, width=2.5)
                    canvas.create_oval(cx - 24, cy - 10, cx - 8, cy - 4, fill=outer_c, outline="")
                    canvas.create_oval(cx + 8, cy - 10, cx + 24, cy - 4, fill=outer_c, outline="")

                root.after(40, animate)

            animate()
            root.mainloop()
        except Exception:
            logging.getLogger("jarvis.hud").exception("FloatingHUD failed to start")
            self.available = False
            self._ready.set()
