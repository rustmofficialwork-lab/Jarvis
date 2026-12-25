"""Clean, movable, glowing blue circular floating HUD for JARVIS v4."""
from __future__ import annotations

import math
import queue
import threading
from typing import Callable, Optional


STATE_COLORS = {
    "IDLE": ("#00a8ff", "#093a6b"),
    "LISTENING": ("#00ffd5", "#0a4f52"),
    "THINKING": ("#a66cff", "#351b63"),
    "SPEAKING": ("#38bdf8", "#0b4f7a"),
}


class FloatingHUD:
    def __init__(
        self,
        enabled: bool = True,
        on_toggle_listen: Optional[Callable[[], None]] = None,
        on_open_dashboard: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
    ):
        self.enabled = enabled
        self.on_toggle_listen = on_toggle_listen
        self.on_open_dashboard = on_open_dashboard
        self.on_quit = on_quit
        self.state = "IDLE"
        self.available = False
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._running = False

    def update_voice_status(self, state: str, detail: str = "") -> None:
        """Map detailed microphone states onto the existing floating HUD states."""
        mapping = {
            "listening_command": "LISTENING",
            "idle_wake_wait": "LISTENING",
            "transcribing": "THINKING",
            "processing": "THINKING",
            "speaking": "SPEAKING",
            "interrupted": "LISTENING",
        }
        self.voice_status = {"state": state, "detail": detail}
        self.set_state(mapping.get(state, "IDLE"))

    def set_state(self, state: str) -> None:
        norm = state.upper()
        if norm not in STATE_COLORS:
            norm = "IDLE"
        self.state = norm
        if self.enabled and self._running:
            self._queue.put(norm)

    def start(self, wait_timeout: float = 1.5) -> bool:
        if not self.enabled:
            return False
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.available = False
            return False
        self._ready.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_tk, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=wait_timeout)
        return self.available

    def stop(self) -> None:
        self._running = False
        self._queue.put("__QUIT__")

    def _run_tk(self) -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("JARVIS HUD")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            size = 96
            bg_key = "#010203"
            root.configure(bg=bg_key)
            try:
                root.wm_attributes("-transparentcolor", bg_key)
            except Exception:
                pass
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{size}x{size}+{sw - size - 28}+{sh - size - 72}")

            canvas = tk.Canvas(root, width=size, height=size, bg=bg_key, highlightthickness=0)
            canvas.pack()

            drag = {"x": 0, "y": 0}

            def on_press(e):
                drag["x"], drag["y"] = e.x, e.y

            def on_motion(e):
                nx = root.winfo_x() + e.x - drag["x"]
                ny = root.winfo_y() + e.y - drag["y"]
                root.geometry(f"+{nx}+{ny}")

            def on_double_click(_e):
                if self.on_toggle_listen:
                    self.on_toggle_listen()

            menu = tk.Menu(root, tearoff=0)
            menu.add_command(label="Toggle Listen", command=lambda: self.on_toggle_listen and self.on_toggle_listen())
            menu.add_command(label="Open Status Dashboard", command=lambda: self.on_open_dashboard and self.on_open_dashboard())
            menu.add_separator()
            menu.add_command(label="Quit JARVIS", command=lambda: (self.stop(), self.on_quit and self.on_quit()))

            def on_right_click(e):
                menu.tk_popup(e.x_root, e.y_root)

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_motion)
            canvas.bind("<Double-Button-1>", on_double_click)
            canvas.bind("<Button-3>", on_right_click)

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

                phase["t"] += 0.14 if self.state == "IDLE" else 0.34
                pulse = 4.0 * math.sin(phase["t"])
                outer_c, inner_c = STATE_COLORS.get(self.state, STATE_COLORS["IDLE"])

                canvas.delete("all")
                cx = cy = size / 2
                r_outer = 34 + pulse
                r_mid = 23 + pulse * 0.45
                r_core = 11
                canvas.create_oval(cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer, outline=outer_c, width=2)
                canvas.create_oval(cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid, fill=inner_c, outline=outer_c, width=2)
                canvas.create_oval(cx - r_core, cy - r_core, cx + r_core, cy + r_core, fill=outer_c, outline="")
                canvas.create_text(cx, size - 8, text=self.state, fill=outer_c, font=("Consolas", 7, "bold"))
                root.after(45, animate)

            animate()
            root.mainloop()
        except Exception:
            self.available = False
            self._ready.set()
