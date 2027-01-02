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

        # Alarm acknowledgment ("uth gaya", "stop alarm", "alarm band karo")
        if re.search(r"\b(?:uth\s+gaya|main\s+uth\s+gaya|i(?:'m|\s+am)\s+awake|stop\s+alarm|alarm\s+band\s+karo|dismiss\s+alarm)\b", low):
            return ReflexMatch("timer_skill", "acknowledge_alarm", {})

        # Active alarms & autonomous missions list
        if re.search(r"\b(?:my\s+alarms|list\s+alarms|show\s+alarms|alarms\s+dikhao|alarms\s+batao|my\s+missions|list\s+missions|scheduled\s+missions|missions\s+dikhao)\b", low):
            return ReflexMatch("timer_skill", "list_missions", {})

        # Morning Protocol / Daily Briefing (preserves 'morning briefing' for workflow_skill)
        if re.search(r"\b(?:morning\s+protocol|subah\s+ka\s+protocol|daily\s+brief(?:ing)?|aaj\s+ka\s+brief(?:ing)?)\b", low):
            return ReflexMatch("workspace_skill", "morning_protocol", {})

        # Background worker missions status
        if re.search(r"\b(?:background\s+(?:tasks?|missions?|jobs?|status)|worker\s+status|mere\s+background\s+(?:tasks?|missions?))\b", low):
            return ReflexMatch("workspace_skill", "list_background_missions", {})

        # Background research-to-file ("background me AI trends par research karke report banao", "research quantum computing and save report")
        m_bg_res = re.search(
            r"\bbackground\s+(?:me|mein|in)\s+(.+?)\s+(?:par\s+)?(?:research|report|study)\b",
            low,
        )
        if not m_bg_res:
            m_bg_res = re.search(
                r"^(.+?)\s+(?:par|pe|ke\s+baare\s+me)\s+research\s+(?:kar(?:ke)?|karke)\s+(?:file|report|notes?)\b",
                low,
            )
        if not m_bg_res:
            m_bg_res = re.search(
                r"\bresearch\s+(.+?)\s+(?:and|aur)\s+(?:save|write|create|banao)\s+(?:a\s+)?(?:report|file|notes?|summary)\b",
                low,
            )
        if m_bg_res:
            topic = m_bg_res.group(1).strip(" ?!.,।")
            if topic:
                return ReflexMatch("workspace_skill", "research_to_file", {"topic": topic, "background": True})

        # Recall / open most recent project or file ("kal wali file kholo", "recent file kholo", "open last project")
        if re.search(r"\b(?:kal\s+wali\s+file|pichh?li\s+file|last\s+(?:file|project)|recent\s+(?:file|project))\b", low) and re.search(
            r"\b(?:kholo|khol\s+do|open|dikhao|launch)\b", low
        ):
            return ReflexMatch("workspace_skill", "open_recent_project", {})

        # Git workspace summary ("git summary", "repo status", "git status")
        if re.search(r"\b(?:git\s+summary|git\s+status|repo\s+status|repository\s+status)\b", low):
            return ReflexMatch("workspace_skill", "git_workspace_summary", {})

        # WhatsApp messaging (always pauses for voice "Haan" confirmation gate)
        m_wa = re.search(
            r"^([a-zA-Z0-9+\s]{2,32}?)\s+ko\s+whatsapp\s+(?:par|pe|me)?\s*(?:message\s+)?bhej(?:o|na\s+hai|do)\s+(?:ki\s+)?(.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if not m_wa:
            m_wa = re.search(
                r"\b(?:send\s+)?whatsapp\s+(?:message\s+)?to\s+([a-zA-Z0-9+\s]{2,32}?)\s+(?:saying|that|:)\s*(.+)$",
                text,
                flags=re.IGNORECASE,
            )
        if m_wa:
            return ReflexMatch(
                "comms_skill",
                "send_whatsapp",
                {"recipient": m_wa.group(1).strip(), "message": m_wa.group(2).strip(" .!?।"), "confirmed": False},
            )

        # Unread emails digest
        if re.search(r"\b(?:unread\s+emails?|check\s+(?:my\s+)?emails?|emails?\s+(?:summarize|padho|batao|check\s+karo)|mere\s+emails?)\b", low):
            return ReflexMatch("comms_skill", "read_unread_emails", {"limit": 5})

        # Voice Contacts Book ("Papa ka number 9876543210 save karo", "Rahul ka email rahul@gmail.com save karo", "mere contacts batao")
        m_cph = re.search(
            r"^([a-zA-Z\s]{2,28}?)\s+ka\s+(?:phone\s+)?(?:number|no\.?)\s+(\+?\d[\d\s\-]{8,16})\s+save\s+kar(?:o|\s+do)\b",
            text,
            flags=re.IGNORECASE,
        )
        if not m_cph:
            m_cph = re.search(
                r"\bsave\s+(?:contact\s+)?([a-zA-Z\s]{2,28}?)(?:'s)?\s+(?:phone\s+|number\s+)?(\+?\d[\d\s\-]{8,16})\b",
                text,
                flags=re.IGNORECASE,
            )
        if m_cph:
            return ReflexMatch("comms_skill", "save_contact", {"name": m_cph.group(1).strip(), "phone": m_cph.group(2).strip()})

        m_cem = re.search(
            r"^([a-zA-Z\s]{2,28}?)\s+ka\s+email\s+([^\s@]+@[^\s@]+\.[^\s@]+)\s+save\s+kar(?:o|\s+do)\b",
            text,
            flags=re.IGNORECASE,
        )
        if not m_cem:
            m_cem = re.search(
                r"\bsave\s+email\s+(?:for\s+)?([a-zA-Z\s]{2,28}?)\s+([^\s@]+@[^\s@]+\.[^\s@]+)\b",
                text,
                flags=re.IGNORECASE,
            )
        if m_cem:
            return ReflexMatch("comms_skill", "save_contact", {"name": m_cem.group(1).strip(), "email_addr": m_cem.group(2).strip()})

        if re.search(r"\b(?:my\s+contacts|saved\s+contacts|list\s+contacts|mere\s+(?:saved\s+)?contacts|contacts\s+batao|contacts\s+dikhao)\b", low):
            return ReflexMatch("comms_skill", "list_contacts", {})

        # Price comparison ("Amazon aur Flipkart par Sony XM5 ka price compare karo", "compare price of iPhone 16")
        m_cmp = re.search(
            r"\b(?:amazon|flipkart).{0,25}\b(?:par|pe|on)\s+(.+?)\s+(?:ka\s+)?price\s+compare\b",
            low,
        )
        if not m_cmp:
            m_cmp = re.search(
                r"\bcompare\s+(?:the\s+)?prices?\s+(?:of|for)\s+(.+)$",
                low,
            )
        if m_cmp:
            prod = m_cmp.group(1).strip(" ?!.,।")
            if prod:
                return ReflexMatch("browser_skill", "compare_prices", {"product": prod})

        # Dual split-screen layout ("VS Code left me aur Chrome right me lagao", "snap vscode left and chrome right")
        m_split = re.search(
            r"^([a-zA-Z0-9\s]{2,24}?)\s+left\s+(?:me|mein|side)?\s*(?:aur|and)\s+([a-zA-Z0-9\s]{2,24}?)\s+right\b",
            low,
        )
        if not m_split:
            m_split = re.search(
                r"\bsnap\s+([a-zA-Z0-9\s]{2,24}?)\s+left\s+(?:and|aur)\s+([a-zA-Z0-9\s]{2,24}?)\s+right\b",
                low,
            )
        if m_split:
            return ReflexMatch(
                "system_skill",
                "arrange_split_screen",
                {"left_app": m_split.group(1).strip(), "right_app": m_split.group(2).strip()},
            )

        # Focus specific open window ("Spotify ko focus karo", "switch to Chrome", "focus VS Code window")
        m_foc = re.search(r"^([a-zA-Z0-9\s]{2,28}?)\s+ko\s+focus\s+kar(?:o|\s+do)\b", low)
        if not m_foc:
            m_foc = re.search(r"\b(?:focus|switch\s+to)\s+([a-zA-Z0-9\s]{2,28}?)(?:\s+window)?$", low)
        if m_foc:
            app_q = m_foc.group(1).strip(" ?!.,।")
            if app_q and app_q not in {"mode", "window"}:
                return ReflexMatch("system_skill", "focus_window", {"app": app_q})

        # Smart folder organizer ("Downloads folder smart organize karo", "Downloads ko clean karke sort kar do")
        m_org = re.search(
            r"\b(downloads?|desktop|documents?|docs)\s*(?:folder\s*)?(?:ko\s+)?(?:smart\s+organize|clean\s+kar(?:ke)?\s+sort|category\s+me\s+sort|sort\s+kar(?:o|\s+do))\b",
            low,
        )
        if m_org:
            return ReflexMatch("files_skill", "smart_organize_folder", {"path": m_org.group(1).strip()})

        # Document Q&A / summarization ("resume.pdf summarize karo", "summarize document report.docx", "is pdf ke key points batao")
        m_doc = re.search(r"\bsummarize\s+(?:document|file|pdf|docx)\s+(.+)$", text, flags=re.IGNORECASE)
        if not m_doc:
            m_doc = re.search(r"^([A-Za-z0-9_.\-\/\\ ]+\.(?:pdf|docx|txt|md|csv))\s+(?:summarize|summary|key\s+points)\b", text, flags=re.IGNORECASE)
        if m_doc:
            return ReflexMatch("files_skill", "summarize_document", {"path": m_doc.group(1).strip(" ?!.,।")})
        if re.search(r"\b(?:is\s+(?:pdf|file|document)\s+ke\s+(?:\d+\s+)?(?:main|key)\s+points|latest\s+(?:pdf|document)\s+summarize)\b", low):
            return ReflexMatch("files_skill", "summarize_document", {"path": ""})

        # Smart Alarm & Conditional Fallback ("subah 5 baje utha dena, agar na uthu toh [task] kar dena", "set alarm for 5 am")
        if re.search(r"\b(?:alarm|utha\s+dena|jago|wake\s+me\s+up)\b", low) and re.search(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)\b", low):
            m_clk = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje)\b", low)
            if m_clk:
                import datetime as _dt
                hr = int(m_clk.group(1))
                mn = int(m_clk.group(2) or 0)
                mer = m_clk.group(3)
                if mer == "pm" and hr < 12:
                    hr += 12
                elif mer == "am" and hr == 12:
                    hr = 0
                elif mer == "baje":
                    if re.search(r"\b(?:shaam|sham|raat|night|evening|dopahar)\b", low) and 1 <= hr < 12:
                        hr += 12
                    elif re.search(r"\b(?:subah|morning|savere)\b", low) and hr == 12:
                        hr = 0
                now_dt = _dt.datetime.now()
                target_dt = now_dt.replace(hour=hr % 24, minute=mn % 60, second=0, microsecond=0)
                if target_dt <= now_dt:
                    target_dt += _dt.timedelta(days=1)
                secs = max(10, int((target_dt - now_dt).total_seconds()))
                repeat_daily = bool(re.search(r"\b(?:har\s+roz|daily|every\s+day|rozana)\b", low))
                fallback_cmd = ""
                m_fb = re.search(
                    r"(?:agar\s+(?:main\s+)?(?:na|nahi)\s+(?:uthu|utha|respond\s+karu)|if\s+i\s+(?:don'?t|do\s+not)\s+(?:wake\s+up|respond))\s*(?:toh|to|then|,)?\s+(.+)$",
                    text,
                    flags=re.IGNORECASE,
                )
                if m_fb:
                    fallback_cmd = m_fb.group(1).strip(" .!?।")
                return ReflexMatch(
                    "timer_skill",
                    "set_alarm",
                    {
                        "seconds": secs,
                        "label": text[:120],
                        "fallback_command": fallback_cmd,
                        "repeat_daily": repeat_daily,
                    },
                )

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
                if not meridiem and 1 <= hr <= 11 and target_dt <= now_dt:
                    pm_dt = now_dt.replace(hour=hr + 12, minute=mn, second=0, microsecond=0)
                    target_dt = pm_dt if pm_dt > now_dt else (target_dt + _dt.timedelta(days=1))
                elif target_dt <= now_dt:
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
        if re.search(r"\b(?:volume\s+(?:up|badhao|zyada|increase|high)|awaz\s+badhao)\b", low):
            return ReflexMatch("system_skill", "media_control", {"action": "volume_up", "steps": 6})
        if re.search(r"\b(?:volume\s+(?:down|kam|decrease|low)|awaz\s+kam(?:\s+karo)?)\b", low):
            return ReflexMatch("system_skill", "media_control", {"action": "volume_down", "steps": 6})
        if re.search(r"\b(?:mute|awaz band)\b", low):
            return ReflexMatch("system_skill", "set_volume", {"level": 0})

        # Media controls (works on YouTube, Spotify, VLC, Chrome, etc.)
        if re.search(r"\b(?:pause\s+(?:karo|music|video|song|media)|play\s+pause|resume\s+(?:music|video|song)|gaana\s+roko|video\s+roko)\b", low) or low_no_q in {"pause", "resume"}:
            return ReflexMatch("system_skill", "media_control", {"action": "play_pause"})
        if re.search(r"\b(?:next\s+(?:song|track|video)|agla\s+gaana|next\s+karo)\b", low):
            return ReflexMatch("system_skill", "media_control", {"action": "next"})
        if re.search(r"\b(?:previous\s+(?:song|track|video)|pichla\s+gaana|pichhla\s+gaana)\b", low):
            return ReflexMatch("system_skill", "media_control", {"action": "previous"})

        # Display brightness
        m_bright = re.search(r"\bbrightness\s*(?:to|ko|set)?\s*(\d{1,3})\s*%?", low)
        if m_bright:
            return ReflexMatch("system_skill", "set_brightness", {"level": max(5, min(100, int(m_bright.group(1))))})
        if re.search(r"\bbrightness\s+(?:full|max|100|zyada|high)\b", low):
            return ReflexMatch("system_skill", "set_brightness", {"level": 100})
        if re.search(r"\bbrightness\s+(?:low|kam|dim)\b", low):
            return ReflexMatch("system_skill", "set_brightness", {"level": 35})

        # Window controls
        if re.search(r"\b(?:minimize\s+window|window\s+minimize(?:\s+karo)?)\b", low):
            return ReflexMatch("system_skill", "window_control", {"action": "minimize"})
        if re.search(r"\b(?:maximize\s+window|window\s+maximize(?:\s+karo)?)\b", low):
            return ReflexMatch("system_skill", "window_control", {"action": "maximize"})
        if re.search(r"\b(?:switch\s+window|window\s+switch(?:\s+karo)?|next\s+window)\b", low):
            return ReflexMatch("system_skill", "window_control", {"action": "switch"})
        if re.search(r"\b(?:show\s+desktop|desktop\s+dikhao)\b", low):
            return ReflexMatch("system_skill", "window_control", {"action": "show_desktop"})

        # Hands-free voice dictation ("type karo: ...", "likho ...")
        m_type = re.match(r"^(?:type\s+karo|type\s+this|type|dictate|likho)\s*[:,-]?\s+(.+)$", text, flags=re.IGNORECASE)
        if m_type and not re.search(r"\b(?:type of|data type)\b", low):
            return ReflexMatch("system_skill", "dictate_text", {"text": m_type.group(1).strip()})

        # Direct YouTube play ("YouTube par Arijit Singh chalao", "play lo-fi on youtube")
        m_yt = re.match(r"^(?:youtube\s+(?:par|pe|me)\s+)(.+?)(?:\s+(?:chalao|play\s+karo|lagao|bajao))?$", text, flags=re.IGNORECASE)
        if not m_yt:
            m_yt = re.match(r"^(?:play|chalao|lagao)\s+(.+?)\s+(?:on\s+youtube|youtube\s+(?:par|pe))$", text, flags=re.IGNORECASE)
        if m_yt:
            return ReflexMatch("web_skill", "play_youtube", {"query": m_yt.group(1).strip()})

        # Persistent reminders list
        if re.search(r"\b(?:my reminders|list reminders|show reminders|mere reminders|reminders batao|reminders dikhao)\b", low):
            return ReflexMatch("timer_skill", "list_reminders", {})

        # Local file finder & latest download opener
        if re.search(r"\b(?:last download|latest download|recent download)\b", low) and re.search(r"\b(?:open|kholo|dikhao)\b", low):
            return ReflexMatch("files_skill", "open_latest_download", {})
        m_find_file = re.match(
            r"^(?:find|search|locate|dhundo|dhoondo)\s+(?:my\s+|meri\s+)?(?:file|pdf|doc|document)\s+(.+?)(?:\s+(?:open|kholo))?$",
            text,
            flags=re.IGNORECASE,
        )
        if not m_find_file:
            m_find_file = re.match(
                r"^(?:my|meri|mera)\s+(.+?)\s+(?:file\s+)?(?:kahan\s+hai|dhundo|dhoondo|open\s+karo|kholo)$",
                text,
                flags=re.IGNORECASE,
            )
            if m_find_file and not re.search(r"\b(?:pdf|doc|docx|xls|xlsx|ppt|txt|zip|csv|jpg|png|resume|invoice|report|notes|file)\b", low):
                m_find_file = None
        if m_find_file:
            want_open = bool(re.search(r"\b(?:open|kholo)\b", low))
            q_file = re.sub(r"\b(?:file|open karo|kholo|open)\b", "", m_find_file.group(1), flags=re.IGNORECASE).strip()
            if q_file:
                return ReflexMatch("files_skill", "find_user_file", {"query": q_file, "open_file": want_open})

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

        # Close apps (EN + Hinglish)
        m_close = re.match(r"^(?:close|quit|band karo)\s+([a-zA-Z0-9 ._-]{2,32})$", low)
        if not m_close:
            m_close = re.match(r"^([a-zA-Z0-9 ._-]{2,32})\s+(?:band karo|close karo|band kar do)$", low)
        if m_close and not re.search(r"\b(?:and then|aur phir)\b", low):
            target = m_close.group(1).strip()
            if target not in {"jarvis", "pc", "computer", "laptop", "system", "awaz", "mic", "microphone"}:
                return ReflexMatch("system_skill", "close_app", {"app": target})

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
