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
    "ERROR": ("#ff5c6c", "#5b1523", "#fecdd3"),
}




def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _render_orb_pil(size: int, t: float, pulse: float, outer_c: str, inner_c: str, accent_c: str, bg_key: str, state: str):
    """Render a crisp 4x-supersampled anti-aliased holographic cyan orb via Pillow."""
    from PIL import Image, ImageDraw, ImageFilter

    scale = 4
    S = size * scale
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
            size = 96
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

            def _run_callback(cb: Optional[Callable[[], None]]) -> None:
                if not cb:
                    return
                def _bg() -> None:
                    try:
                        cb()
                    except Exception:
                        logging.getLogger("jarvis.hud").exception("HUD callback failed")
                threading.Thread(target=_bg, name="jarvis-hud-action", daemon=True).start()

            def on_release(_event):
                # Normal click toggles microphone asynchronously so the orb never freezes.
                if not drag["moved"] and self.on_toggle_listen:
                    _run_callback(self.on_toggle_listen)

            menu = tk.Menu(
                root, tearoff=0,
                bg="#0a1624", fg="#e0f2fe",
                activebackground="#0ea5e9", activeforeground="#ffffff",
                bd=1, relief="solid",
            )
            menu.add_command(
                label="Toggle Listening",
                command=lambda: _run_callback(self.on_toggle_listen),
            )
            menu.add_command(
                label="Settings",
                command=lambda: _run_callback(self.on_open_settings),
            )
            menu.add_command(
                label="Open Dashboard",
                command=lambda: _run_callback(self.on_open_dashboard),
            )
            menu.add_separator()
            menu.add_command(
                label="Quit JARVIS",
                command=lambda: _run_callback(self.on_quit),
            )

            def on_right_click(event):
                try:
                    menu.tk_popup(event.x_root, event.y_root)
                finally:
                    menu.grab_release()

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_motion)
            canvas.bind("<ButtonRelease-1>", on_release)
            canvas.bind("<Button-3>", on_right_click)
            canvas.bind("<Button-2>", on_right_click)  # macOS right-click
            canvas.bind("<Enter>", lambda _e: hover.__setitem__("active", True))
            canvas.bind("<Leave>", lambda _e: hover.__setitem__("active", False))

            self.available = True
            self._ready.set()
            phase = {"t": 0.0}
            try:
                from PIL import Image, ImageDraw, ImageFilter, ImageTk  # noqa: F401
                _pil_ok = True
            except Exception:
                _pil_ok = False
            _img_holder: Dict[str, object] = {"photo": None}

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

                speed = 0.055 if self.state == "IDLE" else (0.14 if self.state in {"LISTENING", "SPEAKING"} else 0.11)
                phase["t"] += speed
                t = phase["t"]
                pulse = math.sin(t * 1.8)
                outer_c, inner_c, accent_c = STATE_COLORS.get(self.state, STATE_COLORS["IDLE"])
                cx = size / 2
                cy = size / 2 - 4

                canvas.delete("all")

                if _pil_ok:
                    try:
                        from PIL import ImageTk
                        frame = _render_orb_pil(size, t, pulse, outer_c, inner_c, accent_c, '#010203' if not bg_key.startswith('#') else bg_key, self.state)
                        photo = ImageTk.PhotoImage(frame)
                        _img_holder["photo"] = photo
                        canvas.create_image(0, 0, image=photo, anchor="nw")
                        if hover["active"]:
                            canvas.create_text(cx, size - 8, text=self.state, fill=accent_c, font=("Segoe UI", 7))
                        root.after(40, animate)
                        return
                    except Exception:
                        pass

                # Compact sleek cyan holographic orb fallback (when Pillow is absent)
                cy = size / 2
                halo_r = 30 + pulse * (2.4 if self.state in {"LISTENING", "SPEAKING"} else 1.4)
                for pad, width in ((6, 1), (2, 1.5)):
                    r = halo_r + pad
                    canvas.create_oval(
                        cx - r, cy - r, cx + r, cy + r,
                        outline=outer_c, width=width,
                    )

                # Smooth counter-rotating orbital arcs
                angle = (t * 68) % 360
                canvas.create_arc(
                    cx - 34, cy - 15, cx + 34, cy + 15,
                    start=angle, extent=150, style="arc",
                    outline=outer_c, width=2,
                )
                canvas.create_arc(
                    cx - 34, cy - 15, cx + 34, cy + 15,
                    start=angle + 180, extent=110, style="arc",
                    outline=accent_c, width=1.5,
                )
                canvas.create_arc(
                    cx - 25, cy - 29, cx + 25, cy + 29,
                    start=(-angle * 0.75) % 360, extent=105, style="arc",
                    outline=inner_c, width=1.5,
                )

                # Inner globe ring
                globe_r = 21 + pulse * 1.0
                canvas.create_oval(
                    cx - globe_r, cy - globe_r, cx + globe_r, cy + globe_r,
                    outline=outer_c, width=1.5,
                )

                # Pulsing central energy core
                core_r = 9 + pulse * (1.8 if self.state == "SPEAKING" else 0.9)
                canvas.create_oval(
                    cx - core_r - 3, cy - core_r - 3, cx + core_r + 3, cy + core_r + 3,
                    outline=inner_c, width=1.5,
                )
                canvas.create_oval(
                    cx - core_r, cy - core_r, cx + core_r, cy + core_r,
                    fill=inner_c, outline=outer_c, width=1.5,
                )
                canvas.create_oval(
                    cx - 3.5, cy - 3.5, cx + 3.5, cy + 3.5,
                    fill="#ecfeff", outline="#ffffff", width=1,
                )

                # Minimal orbiting light dots
                for i in range(6):
                    a = t * 1.45 + i * (math.tau / 6)
                    orbit = 27 + 2.0 * math.sin(t + i)
                    px = cx + math.cos(a) * orbit
                    py = cy + math.sin(a) * orbit * 0.56
                    dot = 1.6 if i % 2 == 0 else 1.1
                    canvas.create_oval(
                        px - dot, py - dot, px + dot, py + dot,
                        fill=accent_c if i % 2 == 0 else outer_c, outline="",
                    )

                # Subtle hover-only status label (no distracting corner dot)
                if hover["active"]:
                    canvas.create_text(
                        cx, size - 10,
                        text=self.state,
                        fill=accent_c,
                        font=("Segoe UI", 7),
                    )

                root.after(40, animate)

            animate()
            root.mainloop()
        except Exception:
            logging.getLogger("jarvis.hud").exception("FloatingHUD failed to start")
            self.available = False
            self._ready.set()
