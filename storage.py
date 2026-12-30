"""
Saves everything in one SQLite database (data/outreach.db) so nothing is lost if you close the app.

Tables
  campaigns     one row per campaign; each mode (real / test) has exactly one "active" campaign
  leads         every lead of every campaign, with its audit, draft email and status
  sends         every email ever sent (daily limit + history)
  sent_history  every address ever emailed in a real campaign (never email twice)
  dnc           do-not-contact list
  settings      company profile and UI switches, stored as JSON

The functions keep the same names and return types the app used with the old JSON files,
so app.py works unchanged. Old JSON data is imported automatically the first time.
"""
import datetime
import json
import os
import re
import sqlite3
from contextlib import contextmanager

import pandas as pd

DATA_DIR = os.getenv("OUTREACH_DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
DB_FILE = os.path.join(DATA_DIR, "outreach.db")
ARCHIVE_DIR = os.path.join(DATA_DIR, "archive")  # Excel copies of archived campaigns (for convenience)

FIELDS = ["company", "website", "email", "contact_name", "phone", "notes"]
COLUMNS = ["id"] + FIELDS + ["status", "need_score", "need_label", "issues_summary", "audit", "subject", "body",
                             "sent_at", "error"]

# Status flow: new -> audited -> drafted -> approved / skipped -> sent / failed

DEFAULT_PROFILE = {
    "company_name": "Acme Agency",
    "company_about": "We design, fix and modernize websites for US small and mid-size "
                     "businesses, and build AI automation (chatbots, lead follow-up, "
                     "booking) and custom software on a contract basis.",
    "services": "- Website redesign and repair\n- Speed, security (SSL) and mobile fixes\n"
                "- SEO basics so customers find you on Google\n"
                "- AI chat assistants and automation\n- Custom software",
    "signature": "Best regards,\nYour Name\nBusiness Development, Acme Agency\nwww.acme-agency.example",
    "physical_address": "Company street address, City, State ZIP",
    "bcc": "",  # e.g. co-founder: gets a hidden copy of every email sent to a client
    "intro_line": "",  # one short line about the company, used in every email
    "help_block": "",  # optional "Here's how we can help" section, added to every email
    "proof_line": "",  # one sentence of credibility, added right after the Acme Agency sentence
}

# Words used to auto-detect columns in your Excel sheet
GUESS = {
    "company": ["company", "business", "name of business", "organization", "firm"],
    "website": ["website", "url", "site", "web", "domain", "hits"],
    "email": ["email", "e-mail", "mail"],
    "contact_name": ["owner", "contact", "first name", "person", "name"],
    "phone": ["phone", "number", "mobile", "cell", "tel"],
    "notes": ["fit", "condition", "status", "notes", "remark", "comment", "working", "service"],
}

# Lead columns have no declared type on purpose: SQLite then keeps each value exactly as given
# (an int need_score stays an int, an empty one stays ''), just like the old JSON files did.
SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id          INTEGER PRIMARY KEY,
    name        TEXT UNIQUE,                 -- archive name, e.g. 2026-11-22_2120_Campaign-22-Nov-2026
    test        INTEGER NOT NULL,            -- 1 = test-mode campaign
    status      TEXT NOT NULL,               -- 'active' or 'archived'
    created_at  TEXT NOT NULL,
    archived_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_mode ON campaigns(test) WHERE status = 'active';
CREATE TABLE IF NOT EXISTS leads (
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,            -- row order in the app
    id, company, website, email, contact_name, phone, notes, status, need_score, need_label,
    issues_summary, audit, subject, body, sent_at, error,
    PRIMARY KEY (campaign_id, position)
);
CREATE INDEX IF NOT EXISTS leads_email ON leads(email);
CREATE TABLE IF NOT EXISTS sends (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,
    email    TEXT NOT NULL,
    company  TEXT NOT NULL DEFAULT '',
    subject  TEXT NOT NULL DEFAULT '',
    campaign TEXT NOT NULL DEFAULT '',
    test     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sends_day ON sends(test, at);
CREATE TABLE IF NOT EXISTS sent_history (email TEXT PRIMARY KEY, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dnc          (email TEXT PRIMARY KEY, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings     (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


@contextmanager
def _db():
    """One short-lived connection per call: safe with Streamlit's threads. Commits on success."""
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_ready_for: str | None = None


def init_db() -> None:
    """Creates the tables, and imports the old JSON files the very first time."""
    global _ready_for
    if _ready_for == DB_FILE:
        return
    with _db() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        if db.execute("SELECT 1 FROM settings WHERE key = 'migrated_from_json'").fetchone() is None:
            _import_json(db)
            db.execute("INSERT INTO settings (key, value) VALUES ('migrated_from_json', ?)", (json.dumps(_now()),))
    _ready_for = DB_FILE


# ---------- small helpers ----------
def _clean(v):
    """pandas/numpy values -> plain Python values SQLite understands."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):  # numpy int64 / float64
        v = v.item()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def _active_id(db, test: bool) -> int:
    row = db.execute("SELECT id FROM campaigns WHERE test = ? AND status = 'active'", (int(test),)).fetchone()
    if row:
        return row["id"]
    return db.execute("INSERT INTO campaigns (test, status, created_at) VALUES (?, 'active', ?)",
                      (int(test), _now())).lastrowid


def _rows_to_df(rows) -> pd.DataFrame:
    df = pd.DataFrame([{c: r[c] for c in COLUMNS} for r in rows], columns=COLUMNS)
    return as_mixed(df.fillna("")) if len(df) else empty_campaign()


def _insert_leads(db, campaign_id: int, records: list[dict]) -> None:
    db.executemany(
        f"INSERT INTO leads (campaign_id, position, {', '.join(COLUMNS)}) "
        f"VALUES (?, ?, {', '.join('?' * len(COLUMNS))})",
        [(campaign_id, pos, *[_clean(rec.get(c, "")) for c in COLUMNS]) for pos, rec in enumerate(records)])


# ---------- column guessing / validation (unchanged) ----------
def guess_mapping(columns: list[str]) -> dict:
    mapping, used = {}, set()
    # A column called just "Name" / "Business" is almost always the company
    exact = next((c for c in columns if str(c).strip().lower() in ("name", "business", "business name")), None)
    if exact:
        mapping["company"] = exact
        used.add(exact)
    for field in ["email", "website", "phone", "company", "contact_name", "notes"]:
        if field in mapping:
            continue
        for kw in GUESS[field]:
            hit = next((c for c in columns if c not in used and kw in str(c).lower()), None)
            if hit:
                mapping[field] = hit
                used.add(hit)
                break
    return mapping


def valid_email(e: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$", (e or "").strip()))


def empty_campaign() -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNS).astype(object)


def as_mixed(df: pd.DataFrame) -> pd.DataFrame:
    """Lets every column hold both text and numbers. pandas 3 otherwise locks a column that only
    contains text (e.g. an empty need_score) to text, and writing a number into it fails."""
    return df.astype(object)


# ---------- the current campaign ----------
def load_campaign(test: bool = False) -> pd.DataFrame:
    init_db()
    with _db() as db:
        cid = _active_id(db, test)
        rows = db.execute("SELECT * FROM leads WHERE campaign_id = ? ORDER BY position", (cid,)).fetchall()
    return _rows_to_df(rows)


def save_campaign(df: pd.DataFrame, test: bool = False) -> None:
    """Replaces the current campaign's leads in one transaction (all or nothing)."""
    init_db()
    records = df.to_dict(orient="records") if len(df) else []
    with _db() as db:
        cid = _active_id(db, test)
        db.execute("DELETE FROM leads WHERE campaign_id = ?", (cid,))
        _insert_leads(db, cid, records)


# ---------- settings: company profile and UI switches ----------
def _get_setting(key: str, default):
    init_db()
    with _db() as db:
        row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def _set_setting(key: str, value) -> None:
    init_db()
    with _db() as db:
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value, ensure_ascii=False)))


def load_profile() -> dict:
    return {**DEFAULT_PROFILE, **_get_setting("profile", {})}


def save_profile(p: dict) -> None:
    _set_setting("profile", p)


def load_ui() -> dict:
    return _get_setting("ui", {})


def save_ui(values: dict) -> None:
    _set_setting("ui", {**load_ui(), **values})


# ---------- do-not-contact list ----------
def load_dnc() -> set[str]:
    init_db()
    with _db() as db:
        return {r["email"] for r in db.execute("SELECT email FROM dnc")}


def add_dnc(emails) -> None:
    init_db()
    with _db() as db:
        db.executemany("INSERT OR IGNORE INTO dnc (email, added_at) VALUES (?, ?)",
                       [(e.strip().lower(), _now()) for e in emails if str(e).strip()])


def save_dnc(emails) -> None:
    """Replaces the whole do-not-contact list (used by the Settings text box)."""
    init_db()
    with _db() as db:
        db.execute("DELETE FROM dnc")
        db.executemany("INSERT OR IGNORE INTO dnc (email, added_at) VALUES (?, ?)",
                       [(e.strip().lower(), _now()) for e in emails if str(e).strip()])


# ---------- everyone ever emailed (never email twice) ----------
def load_sent_history() -> set[str]:
    init_db()
    with _db() as db:
        return {r["email"] for r in db.execute("SELECT email FROM sent_history")}


def add_sent_history(emails) -> None:
    init_db()
    with _db() as db:
        _add_history(db, emails)


def _add_history(db, emails) -> None:
    db.executemany("INSERT OR IGNORE INTO sent_history (email, added_at) VALUES (?, ?)",
                   [(str(e).strip().lower(), _now()) for e in emails if str(e).strip()])


# ---------- campaigns: archive the current one, start fresh, reopen old ones ----------
def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40] or "campaign"


def archive_campaign(label: str, test: bool = False) -> str | None:
    """Archives the current campaign and starts an empty one. Returns the archive name."""
    df = load_campaign(test=test)
    if not len(df):
        return None
    base = f"{datetime.datetime.now():%Y-%m-%d_%H%M}_{'TEST_' if test else ''}{_safe(label)}"
    with _db() as db:
        if not test:  # remember everyone already emailed, so a new sheet never emails them again
            _add_history(db, df.loc[df["status"] == "sent", "email"])
        name, n = base, 2
        while db.execute("SELECT 1 FROM campaigns WHERE name = ?", (name,)).fetchone():
            name, n = f"{base}-{n}", n + 1
        db.execute("UPDATE campaigns SET status = 'archived', name = ?, archived_at = ? "
                   "WHERE test = ? AND status = 'active'", (name, _now(), int(test)))
        _active_id(db, test)  # a fresh, empty campaign
    try:  # an Excel copy is handy to open outside the app; the database is the real record
        os.makedirs(ARCHIVE_DIR, exist_ok=True)
        df.drop(columns=["audit"]).to_excel(os.path.join(ARCHIVE_DIR, name + ".xlsx"), index=False)
    except Exception:
        pass
    return name


def list_archives(test: bool = False) -> list[str]:
    init_db()
    with _db() as db:
        rows = db.execute("SELECT name FROM campaigns WHERE test = ? AND status = 'archived' ORDER BY name DESC",
                          (int(test),)).fetchall()
    return [r["name"] for r in rows]


def open_archive(name: str, test: bool = False) -> None:
    """Reopens an archived campaign. The current one is archived first, so nothing is lost."""
    init_db()
    archive_campaign("auto-saved-before-switching", test=test)
    with _db() as db:
        target = db.execute("SELECT id FROM campaigns WHERE name = ? AND test = ? AND status = 'archived'",
                            (name, int(test))).fetchone()
        if target is None:
            raise ValueError(f"No archived campaign called {name}")
        # drop the empty active campaign, then make the archived one active again
        db.execute("DELETE FROM campaigns WHERE test = ? AND status = 'active'", (int(test),))
        db.execute("UPDATE campaigns SET status = 'active', archived_at = NULL WHERE id = ?", (target["id"],))
    xlsx = os.path.join(ARCHIVE_DIR, name + ".xlsx")  # it is the live campaign again
    if os.path.exists(xlsx):
        os.remove(xlsx)


def _archive_rows(name: str) -> pd.DataFrame:
    init_db()
    with _db() as db:
        rows = db.execute("SELECT l.* FROM leads l JOIN campaigns c ON c.id = l.campaign_id "
                          "WHERE c.name = ? ORDER BY l.position", (name,)).fetchall()
    return _rows_to_df(rows)


def archive_label(name: str) -> str:
    """'2026-11-23_2300_Campaign-23-Nov-2026' -> '23 Nov 2026, 23:00 · Campaign 23 Nov 2026'"""
    try:
        when = datetime.datetime.strptime(name[:15], "%Y-%m-%d_%H%M")
        rest = name[16:].replace("TEST_", "").replace("-", " ")
        return f"{when:%d %b %Y, %H:%M} · {rest}"
    except ValueError:
        return name


def archive_summaries(test: bool = False) -> list[dict]:
    init_db()
    with _db() as db:
        rows = db.execute(
            "SELECT c.name, COUNT(l.position) AS leads, "
            "SUM(l.status = 'sent') AS sent, SUM(l.status = 'drafted') AS drafted, "
            "SUM(l.status = 'approved') AS approved, SUM(l.status = 'new') AS not_checked "
            "FROM campaigns c LEFT JOIN leads l ON l.campaign_id = c.id "
            "WHERE c.test = ? AND c.status = 'archived' GROUP BY c.id ORDER BY c.name DESC", (int(test),)).fetchall()
    return [{"name": r["name"], "label": archive_label(r["name"]), "leads": r["leads"],
             "sent": int(r["sent"] or 0), "drafted": int(r["drafted"] or 0),
             "approved": int(r["approved"] or 0), "not_checked": int(r["not_checked"] or 0)} for r in rows]


# ---------- send log: every email ever sent, for daily limits and history ----------
def log_send(email: str, company: str = "", test: bool = False, subject: str = "") -> None:
    init_db()
    with _db() as db:
        db.execute("INSERT INTO sends (at, email, company, subject, test) VALUES (?, ?, ?, ?, ?)",
                   (_now(), email, company or "", subject or "", int(test)))
        if not test:
            _add_history(db, [email])


def sent_today_count(test: bool = False) -> int:
    """Emails sent today across ALL campaigns (so starting a new campaign can't reset the daily limit)."""
    init_db()
    with _db() as db:
        return db.execute("SELECT COUNT(*) FROM sends WHERE test = ? AND at LIKE ?",
                          (int(test), datetime.date.today().isoformat() + "%")).fetchone()[0]


def all_sent(test: bool = False, current: pd.DataFrame | None = None) -> pd.DataFrame:
    """Everyone ever emailed (one row per address, most detailed record), from the send log,
    the current campaign, every archived campaign, and the never-email-again list."""
    init_db()
    rows = []
    with _db() as db:
        for s in db.execute("SELECT at, company, email, subject, campaign FROM sends WHERE test = ?", (int(test),)):
            rows.append({"Sent on": s["at"], "Business": s["company"], "Email": s["email"],
                         "Subject": s["subject"], "Campaign": s["campaign"]})
        for r in db.execute("SELECT l.sent_at, l.company, l.email, l.subject, c.name FROM leads l "
                            "JOIN campaigns c ON c.id = l.campaign_id "
                            "WHERE c.test = ? AND c.status = 'archived' AND l.status = 'sent'", (int(test),)):
            rows.append({"Sent on": r["sent_at"], "Business": r["company"], "Email": r["email"],
                         "Subject": r["subject"], "Campaign": archive_label(r["name"])})
        if not test:  # addresses we only know from the never-email-again list
            for h in db.execute("SELECT email FROM sent_history"):
                rows.append({"Sent on": "", "Business": "", "Email": h["email"], "Subject": "", "Campaign": ""})
    if current is not None and len(current):
        for _, r in current[current["status"] == "sent"].iterrows():
            rows.append({"Sent on": r["sent_at"], "Business": r["company"], "Email": r["email"],
                         "Subject": r["subject"], "Campaign": "Current campaign"})

    df = pd.DataFrame(rows, columns=["Sent on", "Business", "Email", "Subject", "Campaign"])
    if not len(df):
        return df
    df = df.fillna("")
    df["_key"] = df["Email"].astype(str).str.lower().str.strip()
    df["_known"] = (df["Sent on"].astype(str) != "").astype(int) + (df["Subject"].astype(str) != "").astype(int)
    # keep the most detailed row per address (subject and date known), earliest date first
    df = df.sort_values(["_key", "_known", "Sent on"], ascending=[True, False, True])
    df = df.drop_duplicates("_key").drop(columns=["_key", "_known"])
    df["Sent on"] = df["Sent on"].astype(str).str.replace("T", " ", regex=False).str[:16]  # 2026-11-22 22:17
    return df.sort_values("Sent on", ascending=False).reset_index(drop=True)


# ---------- one-time import of the old JSON files ----------
def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _read_lines(path) -> list[str]:
    try:
        with open(path, encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip()]
    except OSError:
        return []


def _import_json(db) -> None:
    """Copies data/*.json (the old storage) into the database. The JSON files are left untouched."""
    j = lambda name: os.path.join(DATA_DIR, name)  # noqa: E731
    for test, fname in ((False, "campaign.json"), (True, "test_campaign.json")):
        rows = _read_json(j(fname), [])
        cid = db.execute("INSERT INTO campaigns (test, status, created_at) VALUES (?, 'active', ?)",
                         (int(test), _now())).lastrowid
        _insert_leads(db, cid, rows)
    if os.path.isdir(ARCHIVE_DIR):
        for f in sorted(os.listdir(ARCHIVE_DIR)):
            if f.endswith(".json"):
                name = f[:-5]
                cid = db.execute("INSERT INTO campaigns (name, test, status, created_at, archived_at) "
                                 "VALUES (?, ?, 'archived', ?, ?)",
                                 (name, int("_TEST_" in name), _now(), _now())).lastrowid
                _insert_leads(db, cid, _read_json(os.path.join(ARCHIVE_DIR, f), []))
    for line in _read_lines(j("send_log.jsonl")):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        db.execute("INSERT INTO sends (at, email, company, subject, campaign, test) VALUES (?, ?, ?, ?, ?, ?)",
                   (e.get("at", ""), e.get("email", ""), e.get("company", "") or "", e.get("subject", "") or "",
                    e.get("campaign", "") or "", int(bool(e.get("test", False)))))
    _add_history(db, _read_lines(j("sent_history.txt")))
    db.executemany("INSERT OR IGNORE INTO dnc (email, added_at) VALUES (?, ?)",
                   [(e.lower(), _now()) for e in _read_lines(j("do_not_contact.txt"))])
    for key, fname in (("profile", "company_profile.json"), ("ui", "ui_settings.json")):
        value = _read_json(j(fname), None)
        if value is not None:
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                       (key, json.dumps(value, ensure_ascii=False)))
