"""Conversational Presence & Persona Engine for JARVIS v5.5.

Provides natural, zero-latency English/Hinglish/Hindi cues with:
1. Instant listening, thinking, acknowledgment, and calm error cues.
2. Mood-aware tone & humor rules (never jokes on errors/urgent/permission tasks).
3. Restraint rules for brief natural advice (no lecturing).
4. Anti-repetition deque so consecutive cues feel fresh and human.
"""
from __future__ import annotations

import random
import re
from collections import deque
from typing import Deque, Dict, List


_CUE_POOLS: Dict[str, Dict[str, List[str]]] = {
    "listening": {
        "hinglish": [
            "Haan boliye {title}.",
            "Sun raha hoon {title}.",
            "Ji {title}, bataiye.",
            "Ready hoon, boliye.",
            "Boliye, kya karna hai?",
        ],
        "english": [
            "I'm listening, {title}.",
            "Go ahead, {title}.",
            "Yes, {title}?",
            "Listening — what's up?",
        ],
        "hindi": [
            "जी बोलिए {title}।",
            "मैं सुन रहा हूँ {title}।",
            "बताइए, क्या करना है?",
        ],
    },
    "thinking": {
        "hinglish": [
            "Got it, dekh raha hoon.",
            "Ek second, check karta hoon.",
            "Samajh gaya {title}, kaam shuru.",
            "Thoda ruko, best jawab nikaal raha hoon.",
        ],
        "english": [
            "Got it, checking now.",
            "On it — give me a second.",
            "Let me look into that, {title}.",
        ],
        "hindi": [
            "समझ गया, देख रहा हूँ।",
            "एक सेकंड, चेक कर रहा हूँ।",
        ],
    },
    "ack": {
        "hinglish": [
            "Got it!",
            "Done, {title}.",
            "Bilkul, samajh gaya.",
            "Ho gaya {title}.",
        ],
        "english": [
            "Got it!",
            "All set, {title}.",
            "Done.",
        ],
        "hindi": [
            "ठीक है {title}।",
            "हो गया।",
        ],
    },
    "error": {
        "hinglish": [
            "Ek chhota issue aa gaya — check kar raha hoon.",
            "Yeh step fail hua, safe tareeke se dekh raha hoon.",
        ],
        "english": [
            "Ran into a small snag — checking it now.",
            "That step failed; I won't pretend it succeeded.",
        ],
        "hindi": [
            "एक छोटी दिक्कत आ गई है, देख रहा हूँ।",
        ],
    },
}


class PersonaEngine:
    """Lightweight conversational personality and anti-repetition cue manager."""

    def __init__(self, user_title: str = "Boss", default_language: str = "hinglish", history_size: int = 3):
        self.user_title = (user_title or "Boss").strip()
        self.default_language = default_language if default_language in {"hinglish", "english", "hindi"} else "hinglish"
        self.history_size = max(1, int(history_size))
        self._recent: Dict[str, Deque[str]] = {}

    @staticmethod
    def detect_language(text: str, fallback: str = "hinglish") -> str:
        """Detect Devanagari Hindi vs Hinglish vs English from a short utterance."""
        raw = (text or "").strip()
        if not raw:
            return fallback
        if re.search(r"[\u0900-\u097F]", raw):
            return "hindi"
        low = raw.lower()
        hinglish_markers = (
            "kya", "hai", "hain", "karo", "kholo", "batao", "mujhe", "mera",
            "yaar", "bro", "nahi", "acha", "achha", "sun", "bol", "kaise", "kyu", "kyun",
        )
        if any(re.search(rf"\b{m}\b", low) for m in hinglish_markers):
            return "hinglish"
        return "english"

    def pick_cue(self, kind: str, language: str | None = None, rng: random.Random | None = None) -> str:
        """Pick a natural cue without repeating the most recent phrases for that kind."""
        lang = language or self.default_language
        pool_by_lang = _CUE_POOLS.get(kind, _CUE_POOLS["ack"])
        pool = pool_by_lang.get(lang) or pool_by_lang.get("hinglish") or ["Got it!"]
        rendered = [p.format(title=self.user_title) for p in pool]

        hist = self._recent.setdefault(kind, deque(maxlen=min(self.history_size, max(1, len(rendered) - 1))))
        candidates = [c for c in rendered if c not in hist]
        if not candidates:
            candidates = rendered
        chooser = rng if rng is not None else random
        choice = chooser.choice(candidates)
        hist.append(choice)
        return choice

    @staticmethod
    def should_add_tip(intent_type: str, tone: str) -> bool:
        """Allow a brief 1-line helpful tip only in non-urgent conversational flows."""
        if tone == "crisp":
            return False
        if intent_type in {"execute", "permission"}:
            return False
        return True

    def style_prompt_rules(self, tone: str, intent_type: str = "answer") -> str:
        """Return compact conversational presence rules for Brain.build_system_prompt()."""
        if tone == "crisp" or intent_type in {"execute", "permission"}:
            return (
                "Conversational style: Be calm, direct, and zero-joke. "
                "Do not add unsolicited tips during urgent, error, or action-confirmation turns."
            )
        if tone == "professional":
            return (
                "Conversational style: Be warm, clear, respectful, and polished. "
                "Mirror the user's language (English/Hinglish/Hindi). Zero forced jokes."
            )
        return (
            "Conversational style: Sound alive and human — mirror the user's language (English/Hinglish/Hindi). "
            "Use brief natural acknowledgments (never repeating the exact same phrase), "
            "occasional light wit only when the mood is casual, and at most one short helpful tip when genuinely useful. "
            "Never joke during errors or destructive confirmations."
        )

    @staticmethod
    def should_speak_filler(estimated_latency_ms: float, threshold_ms: float = 500.0) -> bool:
        """Skip verbal fillers when a response is already fast (< 500ms)."""
        return float(estimated_latency_ms) >= float(threshold_ms)

    @staticmethod
    def extract_opener(text: str, words: int = 3) -> str:
        """Extract the first few words of a reply so the LLM can avoid repeating them."""
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean:
            return ""
        return " ".join(clean.split()[:max(1, words)]).rstrip(".,!?।:")

    @staticmethod
    def build_variety_rule(recent_openers: List[str]) -> str:
        """Build a dynamic instruction telling the LLM which openers not to repeat."""
        unique = [o for o in dict.fromkeys(o.strip() for o in recent_openers if o and o.strip())][-4:]
        if not unique:
            return "Open naturally and vary your phrasing; do not rely on stock fillers like 'Got it' or 'Sure'."
        quoted = ", ".join(f'"{u}"' for u in unique)
        return (
            f"Do not start this reply with any of your recent openers ({quoted}) "
            "or stock fillers like 'Got it', 'Sure', or 'Bilkul'. Respond naturally in context."
        )

    def generate_dynamic_cue(
        self,
        kind: str,
        context: str = "",
        llm=None,
        language: str | None = None,
    ) -> str:
        """Use the LLM Brain for a fresh context-aware line; fall back safely when offline."""
        lang = language or (self.detect_language(context, self.default_language) if context else self.default_language)
        if llm is not None:
            recent = list(self._recent.get(kind, []))
            avoid = f" Do not repeat: {recent}." if recent else ""
            prompt = (
                f"Generate one short, natural spoken response (max 12 words) for situation '{kind}'. "
                f"Language: {lang}. Address user as '{self.user_title}' only if natural. "
                f"Context: {context[:200] or 'general'}.{avoid}"
            )
            try:
                resp = llm.generate(
                    prompt,
                    system="You are JARVIS. Return only the short spoken line with no quotes or markdown.",
                    tier="fast",
                    use_cache=False,
                    max_tokens=48,
                    task_type="simple",
                )
                if resp.provider != "offline" and resp.text and resp.text.strip():
                    line = resp.text.strip().strip('"').strip("'")
                    hist = self._recent.setdefault(kind, deque(maxlen=self.history_size))
                    hist.append(line)
                    return line
            except Exception:
                pass
        return self.pick_cue(kind, language=lang)
