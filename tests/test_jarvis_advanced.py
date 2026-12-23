from jarvis_advanced import run_council


def test_council_runs_two_drafts_synthesis_and_critic():
    prompts = []

    def model_call(prompt):
        prompts.append(prompt)
        if "JARVIS Architect" in prompt:
            return "Architect draft"
        if "JARVIS Pragmatist" in prompt:
            return "Pragmatist draft"
        if "JARVIS Synthesizer" in prompt:
            return "Combined answer"
        if "Return exactly PASS" in prompt:
            return "PASS"
        raise AssertionError("Unexpected model prompt")

    result = run_council("Explain a design choice", model_call)
    assert result == "Combined answer"
    assert len(prompts) == 4


def test_council_rejects_empty_and_oversized_requests():
    calls = []
    assert "describe the problem" in run_council(" ", lambda p: calls.append(p))
    assert "too long" in run_council("x" * 4001, lambda p: calls.append(p))
    assert calls == []


def test_council_does_not_hide_critic_uncertainty():
    def model_call(prompt):
        if "JARVIS Architect" in prompt:
            return "A"
        if "JARVIS Pragmatist" in prompt:
            return "B"
        if "JARVIS Synthesizer" in prompt:
            return "Answer"
        return "unclear"

    result = run_council("Check this", model_call)
    assert result.startswith("Answer")
    assert "inconclusive" in result
