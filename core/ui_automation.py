"""Windows UI Automation (UIA) Eyes & Hands for JARVIS (zero extra pip dependencies).

Uses built-in Windows .NET UIAutomationClient via hidden PowerShell (CREATE_NO_WINDOW)
so JARVIS can actually see real buttons, textboxes, tabs, and links inside the active
application window and click/type into them reliably.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Dict, List


def _win_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _run_ps_json(script: str, timeout: int = 8) -> Dict[str, object]:
    if sys.platform != "win32":
        return {"ok": False, "supported": False, "error": "Windows UI Automation is only available on Windows."}
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=_win_flags(),
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw:
            err = (proc.stderr or raw or f"PowerShell exited {proc.returncode}").strip()
            return {"ok": False, "supported": True, "error": err[:300]}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"ok": True, "data": data}
    except Exception as exc:
        return {"ok": False, "supported": True, "error": str(exc)}


def inspect_active_window_ui(max_elements: int = 30) -> Dict[str, object]:
    """Read interactive UI elements (buttons, textboxes, tabs, links) of the foreground Windows app."""
    limit = max(5, min(60, int(max_elements)))
    ps = f"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisWin32 {{
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}}
"@
$hwnd = [JarvisWin32]::GetForegroundWindow()
if ($hwnd -eq [IntPtr]::Zero) {{
    @{{ ok = $false; error = "No active window" }} | ConvertTo-Json -Compress
    exit 0
}}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
$winTitle = $root.Current.Name
$cond = [System.Windows.Automation.Condition]::TrueCondition
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$wanted = @('Button','Edit','TabItem','MenuItem','Hyperlink','ListItem','CheckBox','ComboBox','Document')
$items = New-Object System.Collections.ArrayList
for ($i = 0; $i -lt $all.Count -and $items.Count -lt {limit}; $i++) {{
    try {{
        $el = $all.Item($i)
        $ct = $el.Current.ControlType.ProgrammaticName -replace '^ControlType\\.', ''
        if ($wanted -notcontains $ct) {{ continue }}
        $nm = ($el.Current.Name -as [string])
        if (-not $nm -and $ct -ne 'Edit' -and $ct -ne 'Document') {{ continue }}
        $r = $el.Current.BoundingRectangle
        if ([double]::IsInfinity($r.X) -or $r.Width -le 2 -or $r.Height -le 2) {{ continue }}
        [void]$items.Add(@{{
            name = ($nm.Trim())
            type = $ct
            x = [int]($r.X + $r.Width / 2)
            y = [int]($r.Y + $r.Height / 2)
            w = [int]$r.Width
            h = [int]$r.Height
        }})
    }} catch {{}}
}}
@{{ ok = $true; window = $winTitle; count = $items.Count; elements = $items }} | ConvertTo-Json -Depth 4 -Compress
"""
    return _run_ps_json(ps, timeout=8)


def click_ui_element(target_name: str, control_type: str = "") -> Dict[str, object]:
    """Find a visible UI control by name in the foreground window and click/invoke it."""
    clean_name = (target_name or "").strip().replace("'", "''")
    clean_type = (control_type or "").strip().replace("'", "''")
    if not clean_name:
        return {"ok": False, "error": "target_name is required."}
    ps = f"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisUiaMouse {{
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}}
"@
$hwnd = [JarvisUiaMouse]::GetForegroundWindow()
if ($hwnd -eq [IntPtr]::Zero) {{ @{{ ok = $false; error = "No active window" }} | ConvertTo-Json -Compress; exit 0 }}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$needle = '{clean_name}'.ToLowerInvariant()
$typeFilter = '{clean_type}'.ToLowerInvariant()
$found = $null
for ($i = 0; $i -lt $all.Count; $i++) {{
    try {{
        $el = $all.Item($i)
        $nm = ($el.Current.Name -as [string])
        if (-not $nm) {{ continue }}
        $ct = ($el.Current.ControlType.ProgrammaticName -replace '^ControlType\\.', '').ToLowerInvariant()
        if ($typeFilter -and $ct -ne $typeFilter) {{ continue }}
        if ($nm.ToLowerInvariant().Contains($needle)) {{
            $r = $el.Current.BoundingRectangle
            if (-not [double]::IsInfinity($r.X) -and $r.Width -gt 2 -and $r.Height -gt 2) {{
                $found = $el
                break
            }}
        }}
    }} catch {{}}
}}
if ($null -eq $found) {{
    @{{ ok = $false; error = "UI element not found: {clean_name}" }} | ConvertTo-Json -Compress
    exit 0
}}
$invoked = $false
try {{
    $pat = $null
    if ($found.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {{
        $pat.Invoke()
        $invoked = $true
    }}
}} catch {{}}
$r = $found.Current.BoundingRectangle
$cx = [int]($r.X + $r.Width / 2)
$cy = [int]($r.Y + $r.Height / 2)
if (-not $invoked) {{
    [JarvisUiaMouse]::SetCursorPos($cx, $cy) | Out-Null
    Start-Sleep -Milliseconds 40
    [JarvisUiaMouse]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [JarvisUiaMouse]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
}}
@{{ ok = $true; clicked = $found.Current.Name; x = $cx; y = $cy; method = $(if ($invoked) {{'invoke'}} else {{'mouse'}}) }} | ConvertTo-Json -Compress
"""
    return _run_ps_json(ps, timeout=8)


def type_into_ui_element(target_name: str, text: str, submit: bool = False) -> Dict[str, object]:
    """Click/focus a named input control in the active window and type text into it."""
    click_res = click_ui_element(target_name)
    if not click_res.get("ok"):
        return click_res
    from core.desktop_automation import press_hotkey, type_text

    res = type_text(text)
    if not res.get("ok"):
        return res
    if submit:
        press_hotkey("enter")
    return {
        "ok": True,
        "output": f"'{target_name}' me text type kar diya" + (" aur Enter press kiya." if submit else "."),
        "element": click_res.get("clicked", target_name),
    }


def format_ui_summary(inspection: Dict[str, object], max_items: int = 18) -> str:
    """Format UIA inspection dict into a compact text summary for JARVIS Brain/AgentLoop."""
    if not inspection.get("ok"):
        return ""
    win = str(inspection.get("window") or "Unknown Window")
    elements = inspection.get("elements") if isinstance(inspection.get("elements"), list) else []
    parts: List[str] = []
    for el in elements[:max_items]:
        if isinstance(el, dict):
            nm = str(el.get("name") or "").strip()
            tp = str(el.get("type") or "")
            if nm:
                parts.append(f"{tp}('{nm}')")
            elif tp:
                parts.append(tp)
    return f"Active Window: {win} | Interactive UI: {', '.join(parts)}" if parts else f"Active Window: {win}"
