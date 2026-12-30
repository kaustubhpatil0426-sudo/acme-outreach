"""
Sends approved emails through your own email account (Gmail, Outlook, etc.) using SMTP.
"""
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from dotenv import load_dotenv


ENV_FILE = os.path.join(os.path.dirname(__file__), ".env")


def smtp_settings() -> dict:
    # Re-read .env every time, so edits work without restarting the app
    load_dotenv(ENV_FILE, override=True)
    host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    if "gmail" in host:
        password = password.replace(" ", "")  # Google shows app passwords with spaces
    return {
        "host": host,
        "port": int(os.getenv("SMTP_PORT", "587").strip() or 587),
        "user": os.getenv("SMTP_USER", "").strip(),
        "password": password,
        "from_name": os.getenv("FROM_NAME", "Acme Agency").strip(),
    }


def check_settings() -> str | None:
    s = smtp_settings()
    if not s["user"] or not s["password"]:
        return "SMTP_USER and SMTP_PASSWORD are not set in your .env file."
    if s["user"] == "you@yourcompany.com" or s["password"] == "your-app-password":
        return "Your .env still has the example email login. Put in your real email and app password."
    return None


def parse_bcc(text: str) -> list[str]:
    """Turn 'a@x.com, b@y.com' into a clean list of addresses."""
    parts = (text or "").replace(";", ",").replace("\n", ",").split(",")
    return [p.strip() for p in parts if "@" in p.strip()]


def send_email(to_address: str, subject: str, body: str, bcc: list[str] | None = None) -> None:
    # BCC addresses get a copy but are NOT written in the email headers,
    # so the client never sees them.
    s = smtp_settings()
    bcc = [b for b in (bcc or []) if b and b.lower() != to_address.lower()]
    recipients = [to_address] + bcc
    msg = EmailMessage()
    msg["From"] = formataddr((s["from_name"], s["user"]))
    msg["To"] = to_address
    msg["Subject"] = subject
    msg["Reply-To"] = s["user"]
    msg["Message-ID"] = make_msgid(domain=s["user"].split("@")[-1])
    msg["List-Unsubscribe"] = f"<mailto:{s['user']}?subject=unsubscribe>"
    msg.set_content(body)

    context = ssl.create_default_context()
    if s["port"] == 465:
        with smtplib.SMTP_SSL(s["host"], s["port"], context=context, timeout=30) as server:
            server.login(s["user"], s["password"])
            server.send_message(msg, to_addrs=recipients)
    else:
        with smtplib.SMTP(s["host"], s["port"], timeout=30) as server:
            server.starttls(context=context)
            server.login(s["user"], s["password"])
            server.send_message(msg, to_addrs=recipients)
