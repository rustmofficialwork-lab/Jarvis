"""Conversational Presence & Persona Engine for JARVIS v5.9.1.

Provides natural, zero-latency English/Hinglish/Hindi conversational intelligence:
1. Context-aware instant cues (listening, searching, coding, action, vision, thinking, ack, error).
2. Time-aware startup greeting & daily check-in with live metrics and pending tasks.
3. Natural human small-talk & empathy handler (greetings, mood, gratitude, good night).
4. Mood-aware tone rules & anti-repetition deque so JARVIS never sounds robotic.
"""
from __future__ import annotations

import datetime as _dt
import random
import re
from collections import deque
from typing import Deque, Dict, List, Optional


_CUE_POOLS: Dict[str, Dict[str, List[str]]] = {
    "listening": {
        "hinglish": [
            "Haan boliye {title}.",
            "Sun raha hoon {title}.",
            "Ji {title}, bataiye.",
            "Ready hoon, boliye.",
            "Boliye {title}, kya karna hai?",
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
            "Ek second {title}, check karke batata hoon.",
            "Got it, dekh raha hoon.",
            "Samajh gaya {title}, abhi check karta hoon.",
            "Thoda ruko {title}, best jawab nikaal raha hoon.",
        ],
        "english": [
            "Give me a second, {title} — checking now.",
            "On it — let me check that for you.",
            "Let me look into that, {title}.",
        ],
        "hindi": [
            "एक सेकंड {title}, चेक करके बताता हूँ।",
            "समझ गया, देख रहा हूँ।",
        ],
    },
    "searching": {
        "hinglish": [
            "Ek second {title}, live check karke batata hoon.",
            "Abhi online check kar raha hoon {title}, bas ek pal.",
            "Fresh update dekh raha hoon {title}, turant batata hoon.",
            "Ruko {title}, live data nikaal raha hoon.",
        ],
        "english": [
            "One second, {title} — checking live now.",
            "Let me look up the latest info for you, {title}.",
            "Checking live updates right now, {title}.",
        ],
        "hindi": [
            "एक सेकंड {title}, लाइव चेक करके बताता हूँ।",
            "अभी ताज़ा जानकारी देख रहा हूँ {title}।",
        ],
    },
    "coding": {
        "hinglish": [
            "Ruko {title}, soch kar best solution nikaalta hoon.",
            "Logic check kar raha hoon {title}, ek second.",
            "Samajh gaya {title}, clean solution bana raha hoon.",
        ],
        "english": [
            "Let me think through the cleanest solution, {title}.",
            "Analyzing the code now, {title} — one second.",
        ],
        "hindi": [
            "रुकिए {title}, सबसे अच्छा समाधान निकाल रहा हूँ।",
        ],
    },
    "action": {
        "hinglish": [
            "Haan {title}, abhi kar raha hoon.",
            "Turant ho jayega {title}.",
            "On it {title}, abhi karta hoon.",
        ],
        "english": [
            "Right away, {title}.",
            "On it, {title}.",
        ],
        "hindi": [
            "जी {title}, अभी कर रहा हूँ।",
        ],
    },
    "vision": {
        "hinglish": [
            "Screen dekh raha hoon {title}, ek second.",
            "Aapki screen analyze kar raha hoon {title}.",
        ],
        "english": [
            "Taking a look at your screen now, {title}.",
        ],
        "hindi": [
            "आपकी स्क्रीन देख रहा हूँ {title}, एक सेकंड।",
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


_SEARCH_CUE_RE = re.compile(
    r"\b(?:weather|mausam|news|khabar|price|rate|bitcoin|btc|gold|stock|score|match|ipl|cricket|"
    r"search|latest|today|aaj|current|live|google|find online|who is|kya chal raha|kitna hai)\b|मौसम|खबर|ताज़ा",
    flags=re.IGNORECASE,
)
_VISION_CUE_RE = re.compile(
    r"\b(?:screen pe|on screen|screen dekho|look at screen|analyze screen|ye error dekho)\b",
    flags=re.IGNORECASE,
)
_CODING_CUE_RE = re.compile(
    r"\b(?:code|coding|python|javascript|typescript|sql|bug|debug|traceback|refactor|script|algorithm|architect|explain|compare)\b",
    flags=re.IGNORECASE,
)
_ACTION_CUE_RE = re.compile(
    r"\b(?:open|launch|close|volume|mute|screenshot|timer|remind|yaad dilana|lock|play|kholo|band karo|chalao)\b",
    flags=re.IGNORECASE,
)


class PersonaEngine:
    """Lightweight conversational personality, context cue, and natural social intelligence."""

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
            "thak", "shukriya", "namaste", "mausam", "yaad",
        )
        if any(re.search(rf"\b{m}\b", low) for m in hinglish_markers):
            return "hinglish"
        return "english"

    @staticmethod
    def classify_cue_kind(command: str) -> str:
        """Select the most natural spoken reaction category for a user command."""
        text = (command or "").strip()
        if not text:
            return "thinking"
        if _VISION_CUE_RE.search(text):
            return "vision"
        if _SEARCH_CUE_RE.search(text):
            return "searching"
        if _CODING_CUE_RE.search(text):
            return "coding"
        if _ACTION_CUE_RE.search(text):
            return "action"
        return "thinking"

    def _pick_from_list(self, bucket: str, options: List[str], rng: random.Random | None = None) -> str:
        if not options:
            return ""
        hist = self._recent.setdefault(bucket, deque(maxlen=min(self.history_size, max(1, len(options) - 1))))
        candidates = [c for c in options if c not in hist] or options
        chooser = rng if rng is not None else random
        choice = chooser.choice(candidates)
        hist.append(choice)
        return choice

    def pick_cue(
        self,
        kind: str,
        language: str | None = None,
        rng: random.Random | None = None,
        command: str = "",
    ) -> str:
        """Pick a natural, context-aware cue without repeating the most recent phrases."""
        effective_kind = kind
        if kind == "thinking" and command:
            effective_kind = self.classify_cue_kind(command)
        lang = language or (self.detect_language(command, self.default_language) if command else self.default_language)
        if lang == "en":
            lang = "english"
        elif lang == "hi":
            lang = "hindi"
        pool_by_lang = _CUE_POOLS.get(effective_kind, _CUE_POOLS["thinking"])
        pool = pool_by_lang.get(lang) or pool_by_lang.get("hinglish") or ["Got it!"]
        rendered = [p.format(title=self.user_title) for p in pool]
        return self._pick_from_list(f"cue:{effective_kind}:{lang}", rendered, rng=rng)

    def build_startup_greeting(
        self,
        *,
        now: Optional[_dt.datetime] = None,
        metrics: Optional[Dict[str, object]] = None,
        pending_todos: int = 0,
        user_name: str = "",
        just_provisioned: bool = False,
        rng: random.Random | None = None,
    ) -> str:
        """Build a warm, time-of-day aware JARVIS startup greeting with live context (offline fallback)."""
        dt = now or _dt.datetime.now()
        hour = dt.hour
        title = (user_name or self.user_title or "Boss").strip()
        time_str = dt.strftime("%I:%M %p").lstrip("0")

        if just_provisioned:
            openers = [
                f"Sab modules ready ho gaye hain {title} — main online hoon.",
                f"Setup complete ho gaya {title}, ab main poori tarah ready hoon.",
                f"All set {title}! Voice aur desktop control dono ready hain.",
            ]
            closers = [
                "Bataiye sabse pehle kya karna hai?",
                "Koi bhi command dijiye, main sun raha hoon.",
                "Boliye, kahan se shuru karein?",
            ]
            opener = self._pick_from_list("startup:provisioned:open", openers, rng=rng)
            closer = self._pick_from_list("startup:provisioned:close", closers, rng=rng)
        elif 5 <= hour < 12:
            opener = self._pick_from_list(
                "startup:morning:open",
                [
                    f"Good morning {title}! {time_str} ho rahe hain.",
                    f"Good morning {title}! Abhi {time_str} baje hain.",
                    f"Good morning {title}, {time_str} ho rahe hain — naya din shuru!",
                ],
                rng=rng,
            )
            closer = self._pick_from_list(
                "startup:morning:close",
                [
                    "Bataiye aaj kahan se shuru karein?",
                    "Aaj ka kya plan hai?",
                    "Main ready hoon — boliye kya karna hai?",
                ],
                rng=rng,
            )
        elif 12 <= hour < 17:
            opener = self._pick_from_list(
                "startup:afternoon:open",
                [
                    f"Good afternoon {title}! {time_str} baj rahe hain.",
                    f"Afternoon {title}, {time_str} ho rahe hain.",
                    f"Hey {title}, {time_str} baj gaye hain.",
                ],
                rng=rng,
            )
            closer = self._pick_from_list(
                "startup:afternoon:close",
                [
                    "Boliye abhi kis cheez me help karu?",
                    "Sab ready hai — bataiye kya karna hai?",
                    "Kaam kaisa chal raha hai? Boliye kya karu?",
                ],
                rng=rng,
            )
        elif 17 <= hour < 22:
            opener = self._pick_from_list(
                "startup:evening:open",
                [
                    f"Good evening {title}! {time_str} ho rahe hain.",
                    f"Evening {title}, {time_str} baj rahe hain.",
                    f"Hey {title}, shaam ke {time_str} ho rahe hain.",
                ],
                rng=rng,
            )
            closer = self._pick_from_list(
                "startup:evening:close",
                [
                    "Kaam wrap up karna hai ya kuch naya start karein?",
                    "Bataiye aaj shaam kya karna hai?",
                    "Main ready hoon — boliye kya help chahiye?",
                ],
                rng=rng,
            )
        else:
            opener = self._pick_from_list(
                "startup:night:open",
                [
                    f"Late night mode on hai {title}, {time_str} ho rahe hain.",
                    f"Late night session chal raha hai {title}, {time_str} baj rahe hain.",
                ],
                rng=rng,
            )
            closer = self._pick_from_list(
                "startup:night:close",
                [
                    "Main ready hoon — bas aaram ka bhi dhyan rakhna.",
                    "Boliye kya karna hai, jaldi nipta dete hain.",
                ],
                rng=rng,
            )

        extras: List[str] = []
        if isinstance(metrics, dict):
            batt = metrics.get("battery_pct")
            if isinstance(batt, (int, float)):
                plugged = " charging par hai" if metrics.get("battery_plugged") else ""
                extras.append(f"Battery {int(round(batt))}%{plugged}")
        if pending_todos > 0:
            word = "task" if pending_todos == 1 else "tasks"
            extras.append(f"{pending_todos} {word} pending hain")

        if extras:
            return f"{opener} {', aur '.join(extras)}. {closer}"
        return f"{opener} {closer}"

    def handle_social_turn(
        self,
        text: str,
        *,
        now: Optional[_dt.datetime] = None,
        metrics: Optional[Dict[str, object]] = None,
        pending_todos: int = 0,
        user_name: str = "",
        rng: random.Random | None = None,
    ) -> Optional[str]:
        """Handle natural everyday greetings, check-ins, gratitude, and mood instantly."""
        raw = (text or "").strip()
        if not raw:
            return None
        low = re.sub(r"[!?.,।]+", " ", raw.lower())
        low = re.sub(r"\s+", " ", low).strip()
        # Strip optional trailing/leading addressing ("jarvis", "boss", "bro", "yaar")
        core = re.sub(r"^(?:hey|hi|ok|hello|yo)\s+(?:jarvis|bro|yaar)\b\s*", "", low).strip()
        core = re.sub(r"\b(?:jarvis|bhai|bro|yaar|please)\b", "", core).strip()
        core = re.sub(r"\s+", " ", core).strip()
        check = core or low

        title = (user_name or self.user_title or "Boss").strip()
        dt = now or _dt.datetime.now()
        time_str = dt.strftime("%I:%M %p").lstrip("0")

        # 1. Time-of-day greetings
        if re.fullmatch(r"(?:good\s+morning|gm|morning|suprabhat|shubh\s+prabhat)", check):
            extras = []
            if isinstance(metrics, dict) and isinstance(metrics.get("battery_pct"), (int, float)):
                extras.append(f"battery {int(round(float(metrics['battery_pct'])))}% hai")
            if pending_todos > 0:
                extras.append(f"{pending_todos} tasks pending hain")
            status_bit = f" ({', '.join(extras)})" if extras else ""
            options = [
                f"Good morning {title}! {time_str} ho rahe hain{status_bit}. Aaj ka din zabardast banate hain — bataiye kya plan hai?",
                f"Morning {title}! Abhi {time_str} baje hain{status_bit}. Sab systems fresh aur ready hain — kahan se start karein?",
                f"Suprabhat {title}! {time_str} ho rahe hain{status_bit}. Aaj kya conquer karna hai?",
            ]
            return self._pick_from_list("social:morning", options, rng=rng)

        if re.fullmatch(r"(?:good\s+afternoon|afternoon|shubh\s+dopahar)", check):
            options = [
                f"Good afternoon {title}! {time_str} ho rahe hain — kaam kaisa chal raha hai? Koi help chahiye?",
                f"Afternoon {title}! Sab systems ready hain. Bataiye kya karna hai?",
            ]
            return self._pick_from_list("social:afternoon", options, rng=rng)

        if re.fullmatch(r"(?:good\s+evening|evening|shubh\s+sandhya)", check):
            options = [
                f"Good evening {title}! {time_str} baj rahe hain. Din kaisa raha? Bataiye kya help karu?",
                f"Evening {title}! Main online hoon — koi kaam finish karna hai ya relax mode?",
            ]
            return self._pick_from_list("social:evening", options, rng=rng)

        if re.fullmatch(r"(?:good\s+night|gn|night|shubh\s+ratri|so\s+jaata\s+hoon|sone\s+ja\s+raha\s+hoon)", check):
            todo_bit = f" Aapke {pending_todos} tasks save hain, kal yaad dila dunga." if pending_todos > 0 else ""
            options = [
                f"Good night {title}!{todo_bit} Achhi neend lijiye — kal phir milte hain.",
                f"Shubh ratri {title}!{todo_bit} Rest kar lijiye, main standby par hoon.",
            ]
            return self._pick_from_list("social:night", options, rng=rng)

        # 2. Casual hello / wake check-ins
        if re.fullmatch(r"(?:hi|hello|hey|yo|namaste|namaskar|hii+|helo|hello\s+there|are\s+you\s+there|sun\s+rahe\s+ho|u\s+there)", low) or (
            not core and re.fullmatch(r"(?:hey|hi|hello|ok)\s+jarvis", low)
        ):
            options = [
                f"Haan {title}, boliyega! Kya karna hai?",
                f"Hey {title}! Sab ready hai — bataiye kya plan hai?",
                f"Namaste {title}! Main sun raha hoon, boliye.",
                f"Yes {title}, online hoon — kya kaam hai?",
            ]
            return self._pick_from_list("social:hello", options, rng=rng)

        # 3. How are you / status banter
        if re.fullmatch(
            r"(?:how\s+are\s+you|how\s+r\s+u|kaise\s+ho|kaisa\s+hai|kya\s+haal\s+hai|kya\s+haal|sab\s+thik|all\s+good|what'?s\s+up|kya\s+chal\s+raha\s+hai)",
            check,
        ):
            options = [
                f"Ekdam first-class {title}! Sab systems full speed par hain. Aap bataiye kaise hain?",
                f"Main mast hoon {title}, 100% online aur ready. Aapka din kaisa chal raha hai?",
                f"Sab badhiya {title}! Koi kaam ho to seedha bol dijiye.",
            ]
            return self._pick_from_list("social:howareyou", options, rng=rng)

        # 4. Gratitude & appreciation
        if re.fullmatch(
            r"(?:thanks|thank\s+you|thank\s+you\s+so\s+much|thx|shukriya|dhanyawad|nice|awesome|great|badhiya|mast|good\s+job|well\s+done|sahi\s+hai)",
            check,
        ):
            options = [
                f"Anytime {title}! Aur kuch chahiye to bas bol dena.",
                f"Khushi hui sunke {title}! Hamesha ready hoon.",
                f"Mention not {title}! Next kya karna hai?",
            ]
            return self._pick_from_list("social:thanks", options, rng=rng)

        # 5. Mood & empathy check-ins
        if re.search(
            r"\b(?:thak\s+gaya|thak\s+gayi|bahut\s+thak|i(?:'m|\s+am)?\s+tired|exhausted|stressed|mood\s+off|tension\s+hai|bore\s+ho\s+raha|i(?:'m|\s+am)?\s+bored)\b",
            low,
        ):
            if re.search(r"\b(?:bore|bored)\b", low):
                options = [
                    f"Bore mat hoiye {title}! Chahein to YouTube par kuch entertaining chala du, ya koi naya topic discuss karein?",
                    f"Chalo mood fresh karte hain {title} — music chalau, koi fun fact sunau, ya naya mini-game banaye?",
                ]
                return self._pick_from_list("social:bored", options, rng=rng)
            options = [
                f"Thoda break le lijiye {title} — ek glass paani pi lijiye aur 5 minute screen se aankhein hata lijiye. Chahein to light music chala du?",
                f"Aapne kaafi mehnat kar li {title}. 5-10 minute ka break zaroori hai — main tab tak standby par hoon.",
            ]
            return self._pick_from_list("social:tired", options, rng=rng)

        return None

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
        return self.pick_cue(kind, language=lang, command=context)
