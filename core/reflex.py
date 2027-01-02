"""Instant offline deterministic reflex layer (English + Hindi + Hinglish)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional


@dataclass
class ReflexMatch:
    """Describe a deterministic command match and its skill/action parameters."""
    skill: str
    action: str
    params: Dict[str, object]
    source: str = "builtin"


_TIME_EXACT = {"time", "samay", "waqt", "time please", "time now", "current time"}
_DATE_EXACT = {"date", "tarikh", "aaj ki date", "aaj ki tarikh", "today date", "today's date", "current date"}
_BUILDER_ACTION_RE = re.compile(r"\b(?:banao|banado|build a|create a|generate a|make a)\b")
_BUILDER_TARGET_RE = re.compile(
    r"\b(?:website|web app|game|3d|tool|script|app|portfolio|calculator|dashboard|project)\b"
)



_NEGATION_RE = re.compile(
    r"(?:\b(?:don'?t|do not|didn'?t|shouldn'?t|never|avoid|mat|nahi|nahin)\b|मत|नहीं)",
    flags=re.IGNORECASE,
)
_CONTRAST_SPLIT_RE = re.compile(
    r"\s*(?:,|\b(?:but|instead|par|lekin|balki)\b|बल्कि|लेकिन|पर)\s*",
    flags=re.IGNORECASE,
)


def has_negation(text: str) -> bool:
    """Return True when an English, Hinglish, or Hindi command negates an action."""
    return bool(_NEGATION_RE.search(text or ""))


def extract_negation_and_contrast(text: str) -> dict:
    """Split a negated command into negated constraints and any positive contrast clause."""
    raw = (text or "").strip()
    if not has_negation(raw):
        return {"has_negation": False, "negated_clauses": [], "positive_clause": ""}
    clauses = [c.strip() for c in _CONTRAST_SPLIT_RE.split(raw) if c.strip()]
    negated = [c for c in clauses if has_negation(c)]
    positive = [c for c in clauses if not has_negation(c)]
    return {
        "has_negation": True,
        "negated_clauses": negated,
        "positive_clause": positive[-1] if positive else "",
    }


class ReflexEngine:
    """Match supported quick commands without requiring a model or network request."""
    def __init__(self, learned_reflexes_path: Optional[Path] = None):
        """Optionally configure the persisted learned-reflex list."""
        self.learned_reflexes_path = learned_reflexes_path

    def _check_learned(self, text: str) -> Optional[ReflexMatch]:
        """Look up an exact normalized command in learned reflexes; invalid files fail closed."""
        if not self.learned_reflexes_path or not self.learned_reflexes_path.exists():
            return None
        norm = " ".join(re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", text.lower()))
        try:
            items = json.loads(self.learned_reflexes_path.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                return None
            for rec in items:
                if rec.get("trigger") == norm and rec.get("cached_response"):
                    return ReflexMatch(
                        skill="_learned",
                        action="reply",
                        params={"text": str(rec["cached_response"])},
                        source="learned",
                    )
        except (OSError, json.JSONDecodeError):
            pass
        return None

    def match(self, raw_text: str) -> Optional[ReflexMatch]:
        """Return the first deterministic command match, or None when no rule applies."""
        text = (raw_text or "").strip()
        if not text:
            return None
        low = re.sub(r"\s+", " ", text.lower()).strip()
        low_no_q = low.rstrip("?!.")

        # Never fire a blind reflex on a negated command (e.g. "chrome mat kholo", "don't mute").
        if has_negation(low):
            return None

        # Status Dashboard (before generic open/launch)
        if re.search(r"\b(?:status dikhao|open dashboard|show dashboard|jarvis status|dashboard kholo|status dashboard)\b", low):
            return ReflexMatch("_core", "open_dashboard", {})

        # Time-Machine Undo
        if re.search(r"\b(?:undo last|undo action|pichla wapas|pichhla wapas|rollback last|time machine undo)\b", low):
            return ReflexMatch("_core", "undo_last", {})

        # Diagnostics / Self-health
        if re.search(r"\b(?:self test|health check|diagnostics|system check)\b", low):
            return ReflexMatch("_core", "diagnostics", {})

        # Natural spoken reminders (Hinglish + English, relative duration or clock time)
        m_rem_rel = re.search(
            r"\b(?:remind\s+me\s+(?:in\s+)?|yaad\s+dilana\s+(?:in\s+)?)(\d+)\s*(sec|second|seconds|min|minute|minutes|hr|hour|hours|ghante|ghanta)\b(?:\s*(?:baad|mein|me|to|for|that|ki))?\s*(.*)",
            low,
        )
        if not m_rem_rel:
            m_rem_rel = re.search(
                r"\b(\d+)\s*(sec|second|seconds|min|minute|minutes|hr|hour|hours|ghante|ghanta)\s*(?:baad|mein|me)\s*(?:mujhe\s+)?(?:yaad\s+dilana|remind(?:\s+me)?)\s*(?:ki\s+|to\s+)?(.*)",
                low,
            )
        if not m_rem_rel:
            m_rem_rel = re.search(
                r"\bremind\s+me\s+(?:to\s+)?(.+?)\s+in\s+(\d+)\s*(sec|second|seconds|min|minute|minutes|hr|hour|hours)\b",
                low,
            )
            if m_rem_rel:
                rem_msg = m_rem_rel.group(1).strip(" ?!.,।")
                amount = int(m_rem_rel.group(2))
                unit = m_rem_rel.group(3).lower()
                mult = 1 if unit.startswith("sec") else 60 if unit.startswith("min") else 3600
                return ReflexMatch("timer_skill", "set_reminder", {"seconds": amount * mult, "message": rem_msg or "Reminder"})
        if m_rem_rel:
            amount = int(m_rem_rel.group(1))
            unit = m_rem_rel.group(2).lower()
            mult = 1 if unit.startswith("sec") else 60 if unit.startswith("min") else 3600
            rem_msg = (m_rem_rel.group(3) or "").strip(" ?!.,।") or text
            return ReflexMatch("timer_skill", "set_reminder", {"seconds": amount * mult, "message": rem_msg})

        m_rem_at = re.search(
            r"\b(?:remind\s+me\s+at|at)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:to\s+)?(.+)?$",
            low,
        )
        if not m_rem_at:
            m_rem_at = re.search(
                r"\b(\d{1,2})(?::(\d{2}))?\s*baje\s+(.+?)\s*(?:yaad\s+dilana|remind)\b",
                low,
            )
        if m_rem_at and ("remind" in low or "yaad dilana" in low):
            import datetime as _dt
            hr = int(m_rem_at.group(1))
            mn = int(m_rem_at.group(2) or 0)
            meridiem = (m_rem_at.group(3) or "").lower() if len(m_rem_at.groups()) >= 4 else ""
            raw_msg = (m_rem_at.group(4) if len(m_rem_at.groups()) >= 4 else m_rem_at.group(3)) or "Reminder"
            if meridiem == "pm" and hr < 12:
                hr += 12
            elif meridiem == "am" and hr == 12:
                hr = 0
            if 0 <= hr <= 23 and 0 <= mn <= 59:
                now_dt = _dt.datetime.now()
                target_dt = now_dt.replace(hour=hr, minute=mn, second=0, microsecond=0)
                if target_dt <= now_dt:
                    target_dt += _dt.timedelta(days=1)
                secs = max(1, int((target_dt - now_dt).total_seconds()))
                return ReflexMatch("timer_skill", "set_reminder", {"seconds": secs, "message": raw_msg.strip(" ?!.,।") or "Reminder"})

        # Timers (MUST run before generic "start <app>" and "time" checks)
        m_timer = re.search(
            r"\btimer\s+(?:for\s+)?(\d+)\s*(sec|second|seconds|min|minute|minutes|hr|hour|hours)?\b",
            low,
        )
        if not m_timer:
            m_timer = re.search(
                r"\b(\d+)\s*(sec|second|seconds|min|minute|minutes|hr|hour|hours)\s+(?:ka\s+)?timer\b",
                low,
            )
        if m_timer:
            amount = int(m_timer.group(1))
            unit = (m_timer.group(2) or "sec").lower()
            mult = 1 if unit.startswith("sec") else 60 if unit.startswith("min") else 3600
            return ReflexMatch("timer_skill", "set_timer", {"seconds": amount * mult, "label": text})

        # Live Weather (supports both "weather in Delhi" / "Delhi ka mausam" and saved user city)
        if re.search(r"\b(?:weather|mausam|temperature|temp)\b|मौसम", low) and not re.search(r"\b(?:cpu|gpu)\b", low):
            city = ""
            m_city = re.search(r"\b(?:weather|mausam|temperature)\s+(?:in|of|at|for|me)\s+([a-zA-Z\s]{2,32})$", low)
            if not m_city:
                m_city = re.search(r"^([a-zA-Z\s]{2,28})\s+(?:ka|ki|ke)\s+(?:weather|mausam|temperature)\b", low)
            if m_city:
                cand = m_city.group(1).strip()
                if cand not in {"aaj", "today", "abhi", "current", "local", "yahan", "here"}:
                    city = cand.title()
            return ReflexMatch("web_skill", "get_weather", {"city": city})

        # Time & Date (tightened to avoid false hits on "commute time", "today I went...", etc.)
        if "timer" not in low:
            if low_no_q in _TIME_EXACT or re.search(
                r"\b(?:kitne baje|current time|time kya|time batao|time bata|time dikhao|"
                r"what(?:'s| is) (?:the )?time|what time is it|time is it|samay kya|samay batao|waqt kya|waqt batao)\b",
                low,
            ):
                return ReflexMatch("system_skill", "get_time", {})
            if low_no_q in _DATE_EXACT or re.search(
                r"\b(?:aaj ki tarikh|aaj ki date|aaj ka din|what(?:'s| is) (?:the )?date|"
                r"date batao|date kya|today(?:'s)? date|current date)\b",
                low,
            ):
                return ReflexMatch("system_skill", "get_date", {})

        # System metrics
        if re.search(r"\b(?:battery|ram|cpu|disk|system info|pc status)\b", low):
            return ReflexMatch("system_skill", "system_status", {})

        # Volume (word boundaries prevent matching "permute", "commute", "unmute")
        m_vol = re.search(r"\bvolume\s*(?:to|ko|set)?\s*(\d{1,3})\s*%?", low)
        if m_vol:
            return ReflexMatch("system_skill", "set_volume", {"level": max(0, min(100, int(m_vol.group(1))))})
        if re.search(r"\b(?:mute|awaz band)\b", low):
            return ReflexMatch("system_skill", "set_volume", {"level": 0})

        # Screenshot
        if re.search(r"\b(?:screenshot|screen shot|screen capture)\b", low):
            return ReflexMatch("system_skill", "screenshot", {})

        # Lock PC
        if re.search(r"\b(?:lock pc|lock screen|computer lock|pc lock)\b", low):
            return ReflexMatch("system_skill", "lock_pc", {})

        # Local RAG / Knowledge search (before generic open)
        m_kb = re.search(
            r"\b(?:knowledge search|notes search|mere notes me(?: se)?|search (?:my )?notes)\s+(.+)",
            low,
        )
        if m_kb:
            query = re.sub(r"\s+(?:batao|dikhao|search karo|dhundo)$", "", m_kb.group(1).strip()).strip()
            if query:
                return ReflexMatch("rag_skill", "search", {"query": query})

        # Screen Vision
        if re.search(r"\b(?:screen pe|on screen|screen dekho|look at screen|analyze screen|ye error dekho)\b", low):
            return ReflexMatch("vision_skill", "analyze_screen", {"prompt": text})

        # Organize folder (anchored to avoid matching "sort array" or "build...")
        m_org = re.match(r"^(?:please\s+)?(?:organize|sort)\s+(?:folder\s+|my\s+)?(.+)$", low)
        if m_org and not re.search(r"\b(?:build|banao|website|game|array|list|algorithm|numbers|data)\b", low):
            return ReflexMatch("files_skill", "organize_folder", {"path": m_org.group(1).strip()})

        # Marvel-style voice automation protocols (100% hands-free)
        if re.search(r"\b(?:morning briefing|good morning jarvis|subah ka briefing|start my day)\b", low):
            return ReflexMatch("workflow_skill", "run_protocol", {"name": "morning_briefing"})
        if re.search(r"\b(?:work mode|coding mode|dev mode|kaam shuru karo)\b", low):
            return ReflexMatch("workflow_skill", "run_protocol", {"name": "work_mode"})
        if re.search(r"\b(?:focus mode|study mode|padhai mode)\b", low):
            return ReflexMatch("workflow_skill", "run_protocol", {"name": "focus_mode"})
        if re.search(r"\b(?:full report|all systems check|suit status|jarvis report)\b", low):
            return ReflexMatch("workflow_skill", "run_protocol", {"name": "status_briefing"})
        m_proto = re.match(r"^(?:run\s+)?(?:protocol|routine|workflow)\s+([a-z0-9_ -]+)$", low)
        if m_proto:
            return ReflexMatch("workflow_skill", "run_protocol", {"name": m_proto.group(1).strip()})

        # Instant voice calculator
        m_calc = re.match(r"^(?:calculate|calc|compute)\s+([0-9a-zA-Z_+\-*/%.(),\s]+)$", text, flags=re.IGNORECASE)
        if m_calc and re.search(r"\d", m_calc.group(1)):
            return ReflexMatch("productivity_skill", "calculate", {"expression": m_calc.group(1).strip()})

        # Instant voice To-Do management
        m_todo_add = re.match(r"^(?:add\s+(?:a\s+)?(?:todo|to-do|task)|todo\s+add)\s+(.+)$", text, flags=re.IGNORECASE)
        if m_todo_add:
            return ReflexMatch("productivity_skill", "add_todo", {"task": m_todo_add.group(1).strip()})
        if re.search(r"\b(?:my todos|todo list|list todos|show todos|mere tasks|mere todos)\b", low):
            return ReflexMatch("productivity_skill", "list_todos", {})
        m_todo_done = re.match(r"^(?:complete|finish|done)\s+(?:todo|to-do|task)\s+#?(\d+)$", low)
        if m_todo_done:
            return ReflexMatch("productivity_skill", "complete_todo", {"todo_id": int(m_todo_done.group(1))})

        # Instant voice clipboard read
        if re.search(r"\b(?:read clipboard|clipboard me kya hai|clipboard read karo|what(?:'s| is) on (?:my )?clipboard)\b", low):
            return ReflexMatch("productivity_skill", "clipboard_read", {})

        # Instant live web search (English + Hinglish)
        m_web = re.match(r"^(?:google|web search|search online|search web)\s+(.+)$", text, flags=re.IGNORECASE)
        if not m_web:
            m_web = re.match(r"^(?:internet par|google par|online)\s+(.+?)\s+(?:search karo|dhundo|batao)$", text, flags=re.IGNORECASE)
        if m_web and not re.search(r"\b(?:and then|aur phir)\b", low):
            return ReflexMatch("web_skill", "search_web", {"query": m_web.group(1).strip()})

        # Autonomous Builder trigger (word boundaries prevent "happy" matching "app")
        if _BUILDER_ACTION_RE.search(low) and _BUILDER_TARGET_RE.search(low):
            return ReflexMatch("_core", "build_project", {"request": text})

        # Open apps (EN + Hinglish) — defer multi-step prompts to the 4-Agent Swarm
        m_open = re.match(r"^(?:open|launch|start|kholo)\s+(.+)$", low)
        if m_open and not re.search(r"\b(?:and then|aur phir)\b", low):
            app_name = m_open.group(1).strip()
            if app_name not in {"dashboard", "jarvis status", "status"}:
                return ReflexMatch("system_skill", "open_app", {"app": app_name})
        m_hi_open = re.match(r"^(.+?)\s+(?:kholo|open karo|chalu karo)$", low)
        if m_hi_open:
            target = m_hi_open.group(1).strip()
            if target not in {"dashboard", "status"}:
                return ReflexMatch("system_skill", "open_app", {"app": target})

        return self._check_learned(text)
