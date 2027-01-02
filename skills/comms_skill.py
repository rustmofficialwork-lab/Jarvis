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
    "Send WhatsApp messages (with voice approval), save/list voice contacts, "
    "read & summarize unread emails (IMAP), and send emails (SMTP with voice approval)."
)
SKILL_ACTIONS = [
    "send_whatsapp",
    "read_unread_emails",
    "send_email",
    "save_contact",
    "list_contacts",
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


def _contact_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def _resolve_contact(recipient: str, context: Optional[Dict[str, Any]]) -> str:
    raw = (recipient or "").strip()
    if not raw:
        return ""
    ctx = context or {}
    mem = ctx.get("memory")
    if mem is not None and hasattr(mem, "get_preference"):
        slug = _contact_slug(raw)
        if slug:
            saved = str(mem.get_preference(f"contact_{slug}") or "").strip()
            if saved:
                return saved
    return raw


def _resolve_email_contact(recipient: str, context: Optional[Dict[str, Any]]) -> str:
    raw = (recipient or "").strip()
    if not raw or "@" in raw:
        return raw
    ctx = context or {}
    mem = ctx.get("memory")
    if mem is not None and hasattr(mem, "get_preference"):
        slug = _contact_slug(raw)
        if slug:
            saved = str(mem.get_preference(f"email_{slug}") or "").strip()
            if saved and "@" in saved:
                return saved
    return raw


def save_contact(
    name: str = "",
    phone: str = "",
    email_addr: str = "",
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Save a contact's phone number and/or email address into persistent memory for WhatsApp & Email."""
    clean_name = " ".join((name or "").strip().split()).title()
    slug = _contact_slug(clean_name)
    clean_phone = re.sub(r"[^\d+]", "", (phone or "").strip())
    clean_email = (email_addr or "").strip()
    if not slug:
        return {"ok": False, "error": "Contact ka naam bataiye, Boss."}
    if not clean_phone and not clean_email:
        return {"ok": False, "error": f"{clean_name} ka phone number ya email address bataiye, Boss."}
    ctx = context or {}
    mem = ctx.get("memory")
    if mem is None or not hasattr(mem, "set_preference"):
        return {"ok": False, "error": "Memory engine unavailable."}
    saved_parts: List[str] = []
    if clean_phone:
        mem.set_preference(f"contact_{slug}", clean_phone, category="contact")
        saved_parts.append(f"number {clean_phone}")
    if clean_email and "@" in clean_email:
        mem.set_preference(f"email_{slug}", clean_email, category="contact")
        saved_parts.append(f"email {clean_email}")
    if not saved_parts:
        return {"ok": False, "error": "Valid phone number ya email address nahi mila."}
    return {
        "ok": True,
        "name": clean_name,
        "phone": clean_phone,
        "email": clean_email,
        "output": f"Save kar liya Boss: {clean_name} ka {' aur '.join(saved_parts)} yaad rakh liya hai.",
    }


def list_contacts(context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    """List saved voice contacts for WhatsApp and Email."""
    ctx = context or {}
    mem = ctx.get("memory")
    if mem is None or not hasattr(mem, "all_preferences"):
        return {"ok": True, "contacts": {}, "output": "Abhi koi contact saved nahi hai, Boss."}
    prefs = mem.all_preferences() or {}
    book: Dict[str, Dict[str, str]] = {}
    for k, v in prefs.items():
        if k.startswith("contact_"):
            nm = k[len("contact_"):].replace("_", " ").title()
            book.setdefault(nm, {})["phone"] = str(v)
        elif k.startswith("email_"):
            nm = k[len("email_"):].replace("_", " ").title()
            book.setdefault(nm, {})["email"] = str(v)
    if not book:
        return {"ok": True, "contacts": {}, "output": "Abhi koi contact saved nahi hai Boss. Boliye: 'Papa ka number 9876543210 save karo'."}
    lines = []
    for nm, info in sorted(book.items()):
        details = ", ".join(f"{k}: {v}" for k, v in info.items())
        lines.append(f"- {nm} ({details})")
    return {"ok": True, "contacts": book, "output": "Saved contacts:\n" + "\n".join(lines[:15])}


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
    to_addr = _resolve_email_contact(to, context)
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
    if act == "save_contact":
        return save_contact(
            name=str(prm.get("name") or ""),
            phone=str(prm.get("phone") or ""),
            email_addr=str(prm.get("email_addr") or prm.get("email") or ""),
            context=context,
        )
    if act == "list_contacts":
        return list_contacts(context=context)
    return {"ok": False, "error": f"Unknown comms_skill action: {act}"}
