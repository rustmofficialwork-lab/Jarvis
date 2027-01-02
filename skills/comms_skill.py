"""Communication Hub Skill: WhatsApp messaging & Email (IMAP/SMTP) with mandatory Voice Confirmation Gate."""
from __future__ import annotations

import email
from email.header import decode_header
from email.message import EmailMessage
import imaplib
import os
import re
import smtplib
import sys
import time
import urllib.parse
import webbrowser
from typing import Any, Dict, List, Optional

SKILL_DESCRIPTION = (
    "Send WhatsApp messages (with voice approval), read & summarize unread emails (IMAP), "
    "and send emails (SMTP with voice approval)."
)
SKILL_ACTIONS = [
    "send_whatsapp",
    "read_unread_emails",
    "send_email",
]


def _decode_mime_header(value: str) -> str:
    if not value:
        return ""
    parts = []
    for chunk, enc in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return " ".join("".join(parts).split()).strip()


def _resolve_contact(recipient: str, context: Optional[Dict[str, Any]]) -> str:
    raw = (recipient or "").strip()
    if not raw:
        return ""
    ctx = context or {}
    mem = ctx.get("memory")
    if mem is not None and hasattr(mem, "get_preference"):
        key = "contact_" + re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
        saved = str(mem.get_preference(key) or "").strip()
        if saved:
            return saved
    return raw


def send_whatsapp(
    recipient: str = "",
    message: str = "",
    confirmed: bool = False,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Draft and send a WhatsApp message (ALWAYS asks for explicit 'Haan' confirmation first)."""
    who = (recipient or "").strip()
    msg = (message or "").strip()
    if not who or not msg:
        return {
            "ok": False,
            "error": "WhatsApp bhejne ke liye contact aur message dono bataiye, Boss. Example: 'Rahul ko WhatsApp par message bhejo ki 10 min me call karta hoon'.",
        }

    if not confirmed:
        return {
            "ok": True,
            "needs_confirmation": True,
            "pending_step": {
                "action": "skill",
                "params": {
                    "skill": "comms_skill",
                    "action": "send_whatsapp",
                    "args": {"recipient": who, "message": msg, "confirmed": True},
                },
                "reason": f"WhatsApp message to {who}: {msg[:80]}",
            },
            "output": (
                f"Boss, {who} ko WhatsApp par yeh message bhejna hai: '{msg}'. "
                "Kya main send karun? 'Haan' ya 'Cancel' boliye."
            ),
        }

    resolved = _resolve_contact(who, context)
    digits = re.sub(r"[^\d]", "", resolved)
    encoded_msg = urllib.parse.quote(msg)

    # Phone-number path: works immediately on Windows Desktop & WhatsApp Web via wa.me deep link
    if len(digits) >= 10:
        if len(digits) == 10:
            digits = "91" + digits  # Default India country code for 10-digit numbers
        url = f"https://wa.me/{digits}?text={encoded_msg}"
        try:
            if sys.platform == "win32" and hasattr(os, "startfile"):
                os.startfile(url)  # type: ignore[attr-defined]
            else:
                webbrowser.open(url)
        except Exception as exc:
            return {"ok": False, "error": f"WhatsApp open nahi ho paya: {exc}"}
        return {
            "ok": True,
            "recipient": who,
            "url": url,
            "output": f"WhatsApp chat {who} ke liye message ready karke open kar diya hai, Boss.",
        }

    # Contact-name path: launch WhatsApp Desktop & use UI Automation to search + type + send
    try:
        from core.desktop_automation import open_application, press_hotkey, type_text
        from core.ui_automation import click_ui_element

        open_application("whatsapp")
        time.sleep(1.2)
        press_hotkey("ctrl+f")
        time.sleep(0.3)
        type_text(resolved)
        time.sleep(0.7)
        press_hotkey("enter")
        time.sleep(0.4)
        type_text(msg)
        time.sleep(0.25)
        sent = click_ui_element("Send")
        if not sent.get("ok"):
            press_hotkey("enter")
        return {
            "ok": True,
            "recipient": who,
            "output": f"WhatsApp par {who} ko message bhej diya hai, Boss.",
        }
    except Exception as exc:
        return {"ok": False, "error": f"WhatsApp automation fail hui: {exc}"}


def read_unread_emails(
    limit: int = 5,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Fetch and summarize unread emails via IMAP SSL using encrypted credentials."""
    ctx = context or {}
    cfg = ctx.get("config")
    llm = ctx.get("llm")
    addr = str(getattr(cfg, "email_address", "") or "").strip()
    pwd = str(getattr(cfg, "email_app_password", "") or "").strip()
    host = str(getattr(cfg, "email_imap_host", "imap.gmail.com") or "imap.gmail.com").strip()

    if not addr or not pwd:
        return {
            "ok": False,
            "error": (
                "Email abhi configured nahi hai, Boss. Dashboard -> API Keys / Email me apna Email aur App Password save kijiye."
            ),
        }

    lim = max(1, min(15, int(limit)))
    items: List[Dict[str, str]] = []
    try:
        with imaplib.IMAP4_SSL(host, timeout=12) as imap:
            imap.login(addr, pwd)
            imap.select("INBOX", readonly=True)
            status, data = imap.search(None, "UNSEEN")
            if status != "OK" or not data or not data[0]:
                return {"ok": True, "count": 0, "emails": [], "output": "Inbox clean hai Boss, koi unread email nahi hai."}
            ids = data[0].split()[-lim:]
            for msg_id in reversed(ids):
                st, msg_data = imap.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                parsed = email.message_from_bytes(msg_data[0][1])
                items.append({
                    "from": _decode_mime_header(str(parsed.get("From", ""))),
                    "subject": _decode_mime_header(str(parsed.get("Subject", "(No subject)"))),
                    "date": _decode_mime_header(str(parsed.get("Date", ""))),
                })
    except Exception as exc:
        return {"ok": False, "error": f"Email check nahi ho paya ({host}): {exc}"}

    if not items:
        return {"ok": True, "count": 0, "emails": [], "output": "Koi unread email nahi mila, Boss."}

    digest_lines = [f"- {it['from']}: {it['subject']}" for it in items]
    if llm is not None and hasattr(llm, "generate"):
        try:
            resp = llm.generate(
                "Summarize these unread emails concisely in 2-3 natural Hinglish/English sentences for the user:\n"
                + "\n".join(digest_lines),
                system="You are JARVIS Email Assistant. Be crisp, helpful, and highlight urgent items first.",
                tier="fast",
                task_type="chat",
            )
            if getattr(resp, "provider", "offline") != "offline" and len(str(resp.text or "").strip()) >= 12:
                return {"ok": True, "count": len(items), "emails": items, "output": str(resp.text).strip()}
        except Exception:
            pass

    return {
        "ok": True,
        "count": len(items),
        "emails": items,
        "output": f"Aapke {len(items)} unread emails hain:\n" + "\n".join(digest_lines),
    }


def send_email(
    to: str = "",
    subject: str = "",
    body: str = "",
    confirmed: bool = False,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Send an email via SMTP STARTTLS/SSL after explicit voice/text confirmation."""
    to_addr = (to or "").strip()
    subj = (subject or "Message from JARVIS").strip()
    content = (body or "").strip()
    if not to_addr or "@" not in to_addr or not content:
        return {"ok": False, "error": "Valid email address aur message body dono zaroori hain, Boss."}

    if not confirmed:
        return {
            "ok": True,
            "needs_confirmation": True,
            "pending_step": {
                "action": "skill",
                "params": {
                    "skill": "comms_skill",
                    "action": "send_email",
                    "args": {"to": to_addr, "subject": subj, "body": content, "confirmed": True},
                },
                "reason": f"Send email to {to_addr} (Subject: {subj})",
            },
            "output": (
                f"Boss, {to_addr} ko email bhejna hai — Subject: '{subj}', Message: '{content[:120]}'. "
                "Kya main send karun? 'Haan' ya 'Cancel' boliye."
            ),
        }

    ctx = context or {}
    cfg = ctx.get("config")
    addr = str(getattr(cfg, "email_address", "") or "").strip()
    pwd = str(getattr(cfg, "email_app_password", "") or "").strip()
    host = str(getattr(cfg, "email_smtp_host", "smtp.gmail.com") or "smtp.gmail.com").strip()
    port = int(getattr(cfg, "email_smtp_port", 587) or 587)

    if not addr or not pwd:
        return {"ok": False, "error": "Email credentials configured nahi hain (Dashboard -> Email settings me add karein)."}

    try:
        msg = EmailMessage()
        msg["From"] = addr
        msg["To"] = to_addr
        msg["Subject"] = subj
        msg.set_content(content)

        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=12) as srv:
                srv.login(addr, pwd)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=12) as srv:
                srv.ehlo()
                srv.starttls()
                srv.login(addr, pwd)
                srv.send_message(msg)
        return {"ok": True, "to": to_addr, "subject": subj, "output": f"Email {to_addr} ko bhej diya gaya hai, Boss."}
    except Exception as exc:
        return {"ok": False, "error": f"Email send fail hua: {exc}"}


def execute(action: str, params: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    act = (action or "").strip().lower()
    prm = params or {}
    if act == "send_whatsapp":
        return send_whatsapp(
            recipient=str(prm.get("recipient") or prm.get("to") or ""),
            message=str(prm.get("message") or prm.get("text") or ""),
            confirmed=bool(prm.get("confirmed", False)),
            context=context,
        )
    if act == "read_unread_emails":
        return read_unread_emails(limit=int(prm.get("limit", 5)), context=context)
    if act == "send_email":
        return send_email(
            to=str(prm.get("to") or prm.get("recipient") or ""),
            subject=str(prm.get("subject") or "Message from JARVIS"),
            body=str(prm.get("body") or prm.get("message") or ""),
            confirmed=bool(prm.get("confirmed", False)),
            context=context,
        )
    return {"ok": False, "error": f"Unknown comms_skill action: {act}"}
