from pathlib import Path


def test_screen_ocr_uses_sta_and_realistic_timeout():
    source = Path(__file__).resolve().parents[1].joinpath("brain.py").read_text(encoding="utf-8")
    start = source.index("def inspect_screen_context(")
    end = source.index("\ndef ", start + 5)
    function_source = source[start:end]
    assert '"-STA"' in function_source
    assert "timeout=18" in function_source

