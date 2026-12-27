"""Movable cross-platform holographic floating orb for JARVIS v5."""
from __future__ import annotations

import math
import queue
import sys
import threading
from typing import Callable, Dict, Optional


STATE_COLORS: Dict[str, tuple[str, str, str]] = {
    # (outer glow, inner core, accent highlight)
    "IDLE": ("#00d9ff", "#074b72", "#67e8f9"),
    "LISTENING": ("#00ffb8", "#065f46", "#99f6e4"),
    "THINKING": ("#a855f7", "#3b0764", "#e9d5ff"),
    "SPEAKING": ("#38bdf8", "#0c4a6e", "#bae6fd"),
    "ERROR": ("#ff5c6c", "#5b1523", "#fecdd3"),
}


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
            "idle_wake_wait": "LISTENING",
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

            root = tk.Tk()
            self._root = root
            root.title("JARVIS Holographic Orb")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            size = 156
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

            def on_release(_event):
                # Normal click toggles microphone; dragging repositions the orb.
                if not drag["moved"] and self.on_toggle_listen:
                    self.on_toggle_listen()

            def _run_callback(cb: Optional[Callable[[], None]]) -> None:
                if cb:
                    try:
                        cb()
                    except Exception:
                        pass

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

                # Outer neon bloom halo
                halo_r = 49 + pulse * (3.2 if self.state in {"LISTENING", "SPEAKING"} else 2.0)
                for pad, width in ((10, 1), (5, 2), (1, 2)):
                    r = halo_r + pad
                    canvas.create_oval(
                        cx - r, cy - r, cx + r, cy + r,
                        outline=outer_c, width=width,
                        stipple="gray50" if pad == 10 else "",
                    )

                # Dual counter-rotating orbital arcs
                angle = (t * 62) % 360
                canvas.create_arc(
                    cx - 56, cy - 26, cx + 56, cy + 26,
                    start=angle, extent=152, style="arc",
                    outline=outer_c, width=3,
                )
                canvas.create_arc(
                    cx - 56, cy - 26, cx + 56, cy + 26,
                    start=angle + 180, extent=110, style="arc",
                    outline=accent_c, width=2,
                )
                canvas.create_arc(
                    cx - 42, cy - 48, cx + 42, cy + 48,
                    start=(-angle * 0.7) % 360, extent=100, style="arc",
                    outline=inner_c, width=2,
                )

                # Holographic globe shell & meridians
                globe_r = 35 + pulse * 1.4
                canvas.create_oval(
                    cx - globe_r, cy - globe_r, cx + globe_r, cy + globe_r,
                    outline=outer_c, width=2,
                )
                canvas.create_arc(
                    cx - 24, cy - globe_r, cx + 24, cy + globe_r,
                    start=angle, extent=180, style="arc",
                    outline=accent_c, width=1,
                )
                canvas.create_arc(
                    cx - 34, cy - 15, cx + 34, cy + 15,
                    start=0, extent=180, style="arc",
                    outline=outer_c, width=1,
                )
                canvas.create_arc(
                    cx - 34, cy - 15, cx + 34, cy + 15,
                    start=180, extent=180, style="arc",
                    outline=inner_c, width=1,
                )

                # Pulsing central energy core
                core_r = 14 + pulse * (2.2 if self.state == "SPEAKING" else 1.2)
                canvas.create_oval(
                    cx - core_r - 5, cy - core_r - 5, cx + core_r + 5, cy + core_r + 5,
                    outline=inner_c, width=2,
                )
                canvas.create_oval(
                    cx - core_r, cy - core_r, cx + core_r, cy + core_r,
                    fill=inner_c, outline=outer_c, width=2,
                )
                canvas.create_oval(
                    cx - 5, cy - 5, cx + 5, cy + 5,
                    fill="#ecfeff", outline="#ffffff", width=1,
                )

                # Orbiting holographic particles
                for i in range(10):
                    a = t * 1.35 + i * (math.tau / 10)
                    orbit = 45 + 3.5 * math.sin(t + i)
                    px = cx + math.cos(a) * orbit
                    py = cy + math.sin(a) * orbit * 0.56
                    dot = 2.2 if i % 2 == 0 else 1.4
                    canvas.create_oval(
                        px - dot, py - dot, px + dot, py + dot,
                        fill=accent_c if i % 3 == 0 else outer_c, outline="",
                    )

                # Status indicator dot & subtle hover label
                canvas.create_oval(
                    cx + 40, cy + 34, cx + 49, cy + 43,
                    fill=outer_c, outline="#ffffff", width=1,
                )
                if hover["active"] or self.state != "IDLE":
                    canvas.create_text(
                        cx, size - 10,
                        text=self.state,
                        fill=accent_c,
                        font=("Helvetica", 8, "bold"),
                    )

                root.after(40, animate)

            animate()
            root.mainloop()
        except Exception:
            self.available = False
            self._ready.set()
