from pathlib import Path


def test_screen_ocr_uses_sta_and_realistic_timeout():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert '"-STA"' in function_source
    assert "timeout=18" in function_source




def test_screen_ocr_reports_failures_and_uses_installed_language_fallback():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "AvailableRecognizerLanguages" in function_source
    assert "TryCreateFromLanguage($langs[0])" in function_source
    assert "ocr_error" in function_source
    assert "ui_error" in function_source
    assert "Screen inspection timed out after 18 seconds." in function_source
    assert "$ErrorActionPreference = 'Stop'" in function_source
    assert "SystemInformation]::VirtualScreen" in function_source



def test_screen_prompt_explains_ocr_and_ui_failures():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def _build_system_prompt(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "Screen OCR unavailable:" in function_source
    assert "Screen UI inspection unavailable:" in function_source

def test_screen_context_collects_accessibility_metadata_without_values():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "ui_details" in function_source
    assert "AutomationId" in function_source
    assert "IsEnabled" in function_source
    assert "BoundingRectangle" in function_source
    assert "Current.Value" not in function_source


def test_screen_prompt_includes_control_state_and_position():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def _build_system_prompt(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "Accessible Control Details:" in function_source
    assert "enabled" in function_source
    assert "left" in function_source
    assert "top" in function_source
    assert "automation_id" in function_source
    assert "width" in function_source
    assert "height" in function_source



def test_screen_ocr_uses_a_unique_temporary_capture_path():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "tempfile.mkstemp(prefix=f\"jarvis_ocr_{os.getpid()}_\"" in function_source
    assert "os.unlink(tmp_png)" in function_source



def test_screen_ocr_temp_file_is_only_created_when_ocr_is_enabled():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert 'tmp_png = ""' in function_source
    assert "if include_ocr:" in function_source
    assert 'tempfile.mkstemp(prefix=f"jarvis_ocr_{os.getpid()}_"' in function_source
    assert 'if tmp_png and os.path.exists(tmp_png):' in function_source


def test_screen_inspection_timeout_is_reported_for_each_enabled_stage():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert 'if include_ocr:\n            ctx["ocr_error"] = timeout_message' in function_source
    assert 'if include_ui:\n            ctx["ui_error"] = timeout_message' in function_source

def test_screen_inspection_reports_unstructured_and_process_failures_per_stage():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert "PowerShell screen inspection returned no structured result" in function_source
    assert "if proc.returncode != 0:" in function_source
    assert 'if include_ocr and not ctx["ocr_text"] and not ctx["ocr_error"]:' in function_source
    assert 'if include_ui and not ctx["ui_details"] and not ctx["ui_error"]:' in function_source
    assert 'if include_ui:\n            ctx["ui_error"] = failure' in function_source
