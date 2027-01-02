"""Offline Windows OCR + Vision Coordinate-Grid Clicking ("Click What You See").

Provides two real-world click locators when Windows UI Automation (UIA) cannot see
canvas/web/Electron/PDF elements:
1. Built-in Windows 10/11 WinRT `Windows.Media.Ocr.OcrEngine` (100% free & offline).
2. Multimodal Vision LLM coordinate-grid overlay fallback for icons & non-text controls.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _win_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def parse_ocr_boxes(raw_json: str) -> List[Dict[str, object]]:
    """Parse OCR bounding-box JSON returned by Windows WinRT OcrEngine."""
    text = (raw_json or "").strip()
    if not text:
        return []
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        items = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError, TypeError):
        return []
    out: List[Dict[str, object]] = []
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and str(it.get("text") or "").strip():
                out.append({
                    "text": str(it["text"]).strip(),
                    "x": int(round(float(it.get("x", 0)))),
                    "y": int(round(float(it.get("y", 0)))),
                    "w": int(round(float(it.get("w", 0)))),
                    "h": int(round(float(it.get("h", 0)))),
                })
    return out


def match_ocr_target(boxes: List[Dict[str, object]], query: str) -> Optional[Dict[str, object]]:
    """Find best matching OCR text box for query and return center coordinates (x, y)."""
    q = " ".join((query or "").strip().lower().split())
    if not q or not boxes:
        return None
    best: Optional[Tuple[int, Dict[str, object]]] = None
    for b in boxes:
        txt = " ".join(str(b.get("text") or "").lower().split())
        if not txt:
            continue
        score = 0
        if txt == q:
            score = 100
        elif q in txt:
            score = 80 - min(30, abs(len(txt) - len(q)))
        else:
            q_words = [w for w in q.split() if len(w) >= 2]
            if q_words and all(w in txt for w in q_words):
                score = 65
        if score > 0 and (best is None or score > best[0]):
            best = (score, b)
    if best is None:
        return None
    b = best[1]
    cx = int(b["x"]) + max(1, int(b["w"]) // 2)
    cy = int(b["y"]) + max(1, int(b["h"]) // 2)
    return {"x": cx, "y": cy, "label": str(b["text"]), "score": best[0]}


def ocr_locate_text_windows(image_path: Path, query: str) -> Optional[Dict[str, object]]:
    """Locate visible text coordinates on a screenshot using Windows built-in offline WinRT OCR."""
    if os.name != "nt" or not shutil.which("powershell"):
        return None
    img = Path(image_path)
    if not img.exists():
        return None
    safe_path = str(img.resolve()).replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
        "[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]; "
        "[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
        "function Await($op, $t) { "
        "  $m = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0].MakeGenericMethod($t); "
        "  $task = $m.Invoke($null, @($op)); $task.Wait(8000) | Out-Null; return $task.Result "
        "}; "
        f"$sf = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{safe_path}')) ([Windows.Storage.StorageFile]); "
        "$st = Await ($sf.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
        "$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($st)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
        "$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
        "$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
        "if (-not $eng) { Write-Output '[]'; exit 0 }; "
        "$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult]); "
        "$items = @(); "
        "foreach ($ln in $res.Lines) { "
        "  $minX = 999999; $minY = 999999; $maxX = 0; $maxY = 0; "
        "  foreach ($w in $ln.Words) { "
        "    $r = $w.BoundingRect; "
        "    if ($r.X -lt $minX) { $minX = $r.X }; if ($r.Y -lt $minY) { $minY = $r.Y }; "
        "    if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }; "
        "    if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }; "
        "    $items += [pscustomobject]@{ text=$w.Text; x=[int]$r.X; y=[int]$r.Y; w=[int]$r.Width; h=[int]$r.Height } "
        "  }; "
        "  if ($maxX -gt $minX) { "
        "    $items += [pscustomobject]@{ text=$ln.Text; x=[int]$minX; y=[int]$minY; w=[int]($maxX-$minX); h=[int]($maxY-$minY) } "
        "  } "
        "}; "
        "$items | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
            creationflags=_win_flags(),
        )
        if proc.returncode != 0:
            return None
        boxes = parse_ocr_boxes(proc.stdout or "")
        return match_ocr_target(boxes, query)
    except Exception:
        return None


def draw_coordinate_grid(image_path: Path, out_path: Path, cols: int = 8, rows: int = 6) -> Tuple[int, int]:
    """Overlay a lightweight coordinate reference grid on a screenshot copy for Vision LLM targeting."""
    from PIL import Image, ImageDraw  # type: ignore

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        draw = ImageDraw.Draw(rgb)
        step_x = max(1, w // cols)
        step_y = max(1, h // rows)
        for c in range(1, cols):
            x = c * step_x
            draw.line([(x, 0), (x, h)], fill=(0, 217, 255), width=1)
            draw.text((x + 3, 4), str(x), fill=(0, 255, 255))
        for r in range(1, rows):
            y = r * step_y
            draw.line([(0, y), (w, y)], fill=(0, 217, 255), width=1)
            draw.text((4, y + 3), str(y), fill=(0, 255, 255))
        rgb.save(out_path, "PNG")
        return w, h


def _parse_vision_coords(raw: str, max_w: int = 7680, max_h: int = 4320) -> Optional[Dict[str, object]]:
    text = (raw or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(obj, dict) or not obj.get("found", True):
        return None
    if "x" not in obj or "y" not in obj:
        return None
    try:
        x = int(round(float(obj["x"])))
        y = int(round(float(obj["y"])))
    except (TypeError, ValueError):
        return None
    if 0 <= x <= max_w and 0 <= y <= max_h:
        return {"x": x, "y": y, "label": str(obj.get("label") or "").strip()}
    return None


def vision_locate_target(
    target: str,
    *,
    llm: Any = None,
    image_path: Optional[Path] = None,
) -> Dict[str, object]:
    """Locate a UI target on screen via offline Windows OCR first, then Vision LLM coordinate grid."""
    clean_target = (target or "").strip()
    if not clean_target:
        return {"ok": False, "error": "Target name is required."}

    created_temp = False
    shot_path: Optional[Path] = Path(image_path) if image_path else None
    if shot_path is None:
        from core.vision import capture_screenshot
        cap = capture_screenshot()
        if not cap.get("ok"):
            return {"ok": False, "error": str(cap.get("error") or "Could not capture screen.")}
        shot_path = Path(str(cap["path"]))
        created_temp = True

    grid_path: Optional[Path] = None
    try:
        # 1. Free 100% offline Windows OCR locator
        ocr_hit = ocr_locate_text_windows(shot_path, clean_target)
        if ocr_hit:
            return {
                "ok": True,
                "x": int(ocr_hit["x"]),
                "y": int(ocr_hit["y"]),
                "label": str(ocr_hit.get("label") or clean_target),
                "method": "windows-ocr",
            }

        # 2. Vision LLM coordinate-grid fallback (for icons & non-text UI)
        if llm is not None and hasattr(llm, "analyze_image"):
            max_w, max_h = 3840, 2160
            target_img = shot_path
            try:
                with tempfile.NamedTemporaryFile(prefix="jarvis_grid_", suffix=".png", delete=False) as tf:
                    grid_path = Path(tf.name)
                max_w, max_h = draw_coordinate_grid(shot_path, grid_path)
                target_img = grid_path
            except Exception:
                target_img = shot_path
            prompt = (
                f"Locate the exact center pixel (x, y) of UI element: '{clean_target}' "
                f"in this {max_w}x{max_h} screenshot (cyan grid lines mark exact pixel x/y values). "
                'Respond ONLY with JSON: {"found": true, "x": 123, "y": 456, "label": "..."} '
                'or {"found": false}.'
            )
            resp = llm.analyze_image(target_img, prompt)
            if getattr(resp, "provider", "offline") != "offline":
                coords = _parse_vision_coords(str(getattr(resp, "text", "") or ""), max_w=max_w, max_h=max_h)
                if coords:
                    return {
                        "ok": True,
                        "x": int(coords["x"]),
                        "y": int(coords["y"]),
                        "label": str(coords.get("label") or clean_target),
                        "method": f"vision-grid:{resp.provider}",
                    }

        return {"ok": False, "error": f"Screen par '{clean_target}' locate nahi ho paya."}
    finally:
        if grid_path is not None:
            grid_path.unlink(missing_ok=True)
        if created_temp and shot_path is not None:
            shot_path.unlink(missing_ok=True)


def vision_click_target(target: str, *, llm: Any = None) -> Dict[str, object]:
    """Locate a visual UI target on screen (OCR -> Vision Grid) and perform a real mouse click."""
    loc = vision_locate_target(target, llm=llm)
    if not loc.get("ok"):
        return loc
    from core.desktop_automation import gui_click
    x, y = int(loc["x"]), int(loc["y"])
    click_res = gui_click(x, y)
    if not click_res.get("ok"):
        return click_res
    return {
        "ok": True,
        "clicked": str(loc.get("label") or target),
        "x": x,
        "y": y,
        "method": str(loc.get("method") or "vision"),
        "output": f"Clicked '{loc.get('label') or target}' at ({x}, {y}) via {loc.get('method')}.",
    }
