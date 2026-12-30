"""
Writes outreach emails with DeepSeek, using exactly the same instructions and facts
as the Claude writer, so every other feature of the app works the same.

Needs DEEPSEEK_API_KEY in .env (from https://platform.deepseek.com).
Note: lead details (business name, website, audit findings) are sent to DeepSeek's servers.
"""
import json
import os

import requests

from email_writer import Email, build_system_prompt, build_user_message

API_URL = "https://api.deepseek.com/chat/completions"


def deepseek_model() -> str:
    return os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"


def deepseek_available() -> bool:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    return key.startswith("sk-") and "xxxx" not in key and len(key) > 20


def write_email_deepseek(lead: dict, audit: dict, profile: dict) -> Email:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set in your .env file.")

    system = build_system_prompt(profile) + (
        '\nReply with ONLY a JSON object of the form {"subject": "...", "body": "..."}. '
        "Use \\n for line breaks inside the body.")
    payload = {
        "model": deepseek_model(),
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": build_user_message(lead, audit)}],
        "response_format": {"type": "json_object"},
        "max_tokens": 1500,
        "temperature": 0.7,
        "stream": False,
    }
    try:
        r = requests.post(API_URL, json=payload, timeout=90,
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except requests.RequestException as e:
        raise RuntimeError(f"Could not reach DeepSeek: {e}") from e

    if r.status_code == 401:
        raise RuntimeError("DeepSeek rejected the API key (401). Check DEEPSEEK_API_KEY in .env.")
    if r.status_code == 402:
        raise RuntimeError("DeepSeek account has no balance left (402). Top up at platform.deepseek.com.")
    if r.status_code == 429:
        raise RuntimeError("DeepSeek is busy or rate-limited (429). Try again in a minute.")
    if r.status_code >= 400:
        raise RuntimeError(f"DeepSeek error {r.status_code}: {r.text[:200]}")

    try:
        choice = r.json()["choices"][0]
        data = json.loads(choice["message"]["content"])
        email = Email(subject=str(data["subject"]).strip(), body=str(data["body"]).strip())
    except (KeyError, IndexError, ValueError, TypeError) as e:
        raise RuntimeError(f"DeepSeek returned an unexpected answer: {r.text[:200]}") from e
    if not email.subject or not email.body:
        raise RuntimeError("DeepSeek returned an empty email.")
    return email
