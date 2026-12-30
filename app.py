"""
Acme Outreach: import leads -> audit websites -> AI writes emails -> you approve -> send.
Run with:  streamlit run app.py   (or double-click run.bat)
"""
import io
import json
import os
import random
import time
import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

import storage  # noqa: E402
from website_audit import audit_website, summarize, need_score, need_label, SEVERITY_ORDER  # noqa: E402
from email_writer import write_email, add_footer, MODEL  # noqa: E402
from email_sender import send_email, check_settings, smtp_settings, parse_bcc  # noqa: E402
from template_writer import write_email_template, choose_style, STYLE_LABELS  # noqa: E402
from deepseek_writer import write_email_deepseek, deepseek_available, deepseek_model  # noqa: E402
import charts  # noqa: E402
from issue_ranker import rank_issues  # noqa: E402
from priority import (add_priority, IMPORTANT as PRI_IMPORTANT, MAYBE as PRI_MAYBE,  # noqa: E402
                      NOT_IMPORTANT as PRI_NOT, NOT_CHECKED as PRI_NOT_CHECKED, ORDER as PRI_ORDER)


W_TEMPLATE = "📝 Template (free, no AI)"
W_CLAUDE = "🤖 AI with Claude"
W_DEEPSEEK = "🐋 AI with DeepSeek"
WRITERS = [W_TEMPLATE, W_CLAUDE, W_DEEPSEEK]


def writer_ready(w: str) -> bool:
    return w == W_TEMPLATE or (w == W_CLAUDE and ai_available()) or (w == W_DEEPSEEK and deepseek_available())


def default_writer() -> str:
    return W_CLAUDE if ai_available() else W_DEEPSEEK if deepseek_available() else W_TEMPLATE


def write_with(w: str, lead: dict, audit: dict, client=None):
    """Write one email with the chosen writer. Every writer returns the same Email(subject, body)."""
    if w == W_CLAUDE:
        return write_email(lead, audit, profile, client)
    if w == W_DEEPSEEK:
        return write_email_deepseek(lead, audit, profile)
    return write_email_template(lead, audit, profile)


def ai_available() -> bool:
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    return key.startswith("sk-ant-") and "xxxx" not in key and len(key) > 30

st.set_page_config(page_title="Acme Outreach", page_icon=":material/mail:", layout="wide")

st.sidebar.markdown("### :material/mail: Acme Outreach")
st.sidebar.caption("Website checks → personal emails → more clients")
def _save_test_mode():
    storage.save_ui({"test_mode": st.session_state.test_mode})


if "test_mode" not in st.session_state:  # remember Test mode even after the app restarts
    st.session_state.test_mode = bool(storage.load_ui().get("test_mode", False))
TEST_MODE = st.sidebar.toggle(
    "🧪 Test mode", key="test_mode", on_change=_save_test_mode,
    help="Uses a separate practice campaign. Your real leads are not loaded and can't be sent.")
SHOW_DASH = st.sidebar.toggle(
    "📊 Dashboard", value=False,
    help="Turn on to see charts of your campaign. Turn off to go back to the steps.")
if st.session_state.get("loaded_mode") != TEST_MODE:
    st.session_state.df = storage.load_campaign(test=TEST_MODE)
    st.session_state.loaded_mode = TEST_MODE


def df() -> pd.DataFrame:
    return st.session_state.df


def save():
    storage.save_campaign(st.session_state.df, test=TEST_MODE)


def set_row(idx, **values):
    d = st.session_state.df
    for k, v in values.items():
        if d[k].dtype != object:          # pandas 3: a text-only column can't take a number
            d[k] = d[k].astype(object)
        d.at[idx, k] = v


profile = storage.load_profile()


def setup_problems(p: dict) -> list[str]:
    """Things that must be fixed in Settings before emailing real clients."""
    probs = []
    if "Your Name" in p.get("signature", "") or not p.get("signature", "").strip():
        probs.append("Your email signature still says \"Your Name\".")
    addr = p.get("physical_address", "").strip()
    if not addr or addr == storage.DEFAULT_PROFILE["physical_address"]:
        probs.append("The company physical address is missing (required by US law).")
    elif not any(ch.isdigit() for ch in addr) or len(addr.split(",")) < 3:
        probs.append("The company address looks incomplete. US law needs a full postal address "
                     "(street or building, area, city and PIN/ZIP code), not just a city.")
    return probs


def widget_keys(i, r):
    # Key depends on the email's content, so a rewritten or newly imported email
    # always shows its own fresh text (never leftover text from another lead).
    tag = abs(hash((str(r["email"]), str(r["subject"]), str(r["body"]))))
    return f"s_{i}_{tag}", f"b_{i}_{tag}"


def flash(msg: str, kind: str = "success"):
    """Remember a result message so it is still shown after the page refreshes."""
    st.session_state.setdefault("flash", []).append((kind, msg))


def show_flash():
    icons = {"success": "✅", "warning": "⚠️", "error": "❌", "info": "ℹ️"}
    for kind, msg in st.session_state.pop("flash", []):
        getattr(st, kind)(msg, icon=icons[kind])
        st.toast(msg.split("\n")[0][:120], icon=icons[kind])


def is_own_address(addr: str, own: str) -> bool:
    """True for your own address, including Gmail '+tag' variants (you+test1@gmail.com)."""
    try:
        user, dom = addr.strip().lower().split("@")
        own_user, own_dom = own.strip().lower().split("@")
    except ValueError:
        return False
    return dom == own_dom and user.split("+")[0] == own_user.split("+")[0]


def email_problem(subject: str, body: str) -> str | None:
    if not subject.strip() or not body.strip():
        return "The subject or email text is empty."
    if "Your Name" in body and not TEST_MODE:  # test emails only go to you, so allow it there
        return ("This email still contains \"Your Name\". Fix your signature in ⚙️ Settings, "
                "then click Rewrite, or edit the text here.")
    return None

# ---------- Page header ----------
with st.container(horizontal=True, vertical_alignment="center"):
    st.title("Acme Outreach", anchor=False, width="content")
    if TEST_MODE:
        st.badge("Test mode · only emails you", icon=":material/science:", color="orange")
    else:
        st.badge("Real campaign · emails go to clients", icon=":material/radio_button_checked:", color="red")
st.caption("Find real problems on prospects' websites, then send short, personal emails that get replies.")

if TEST_MODE:
    st.sidebar.warning("Practice campaign only. Real leads are hidden and safe.", icon=":material/science:")
else:
    st.sidebar.error("REAL campaign: emails here go to real clients.", icon=":material/warning:")

# ---------- Campaign menu: start fresh, reopen old campaigns, refresh ----------
with st.sidebar.popover("Campaign", icon=":material/folder_open:", width="stretch",
                        help="Start a new campaign for a new leads sheet, or reopen an old one."):
    st.caption(f"Current {'test ' if TEST_MODE else ''}campaign: **{len(df())} leads**")
    st.markdown("**Start a new campaign**")
    st.caption("Saves the current campaign to the archive (with an Excel copy) and starts empty. "
               "Settings stay, and anyone already emailed will never be emailed again.")
    arch_label = st.text_input("Name to save the current campaign as",
                               value=f"Campaign {datetime.date.today():%d %b %Y}", key="arch_label")
    arch_sure = st.checkbox("Yes, archive it and start empty", key="arch_sure")
    if st.button("Start new campaign", type="primary", icon=":material/add_circle:", width="stretch",
                 disabled=not (arch_sure and len(df()))):
        saved = storage.archive_campaign(arch_label, test=TEST_MODE)
        st.session_state.df = storage.load_campaign(test=TEST_MODE)
        flash(f"New empty campaign started. The old one is saved in the archive as \"{saved}\" "
              "(data/archive, with an Excel copy). Upload your new sheet in step 1.")
        st.session_state.goto_step = ":material/upload_file: 1. Add leads"
        st.rerun()
    archives = storage.list_archives(TEST_MODE)
    if archives:
        st.divider()
        pick_arch = st.selectbox("Open an old campaign", archives, key="pick_arch",
                                 help="The current campaign is archived first, so nothing is lost.")
        if st.button("Open it", icon=":material/history:", width="stretch"):
            storage.open_archive(pick_arch, test=TEST_MODE)
            st.session_state.df = storage.load_campaign(test=TEST_MODE)
            flash(f"Opened \"{pick_arch}\". Your previous campaign was saved to the archive first.")
            st.rerun()
    st.divider()
    if st.button("Refresh", icon=":material/refresh:", width="stretch",
                 help="Reloads your leads and settings from disk."):
        st.session_state.df = storage.load_campaign(test=TEST_MODE)
        flash("Refreshed.", "info")
        st.rerun()
counts = df()["status"].value_counts().to_dict() if len(df()) else {}
total = len(df())
with st.sidebar:
    st.markdown("#### :material/monitoring: Campaign at a glance")
    a, b = st.columns(2)
    a.metric("👥 Leads", total, border=True, help="All businesses in this campaign.")
    try:
        imp = int((add_priority(df())["priority"] == PRI_IMPORTANT).sum()) if total else 0
    except Exception:
        imp = 0
    b.metric("⭐ Important", imp, border=True, help="Leads worth emailing first (step 2).")
    a.metric("✍️ To review", counts.get("drafted", 0), border=True, help="Written, waiting for your approval.")
    b.metric("✅ Approved", counts.get("approved", 0), border=True, help="Approved, waiting to be sent.")
    a.metric("📨 Sent", counts.get("sent", 0), border=True)
    b.metric("❌ Failed", counts.get("failed", 0), border=True, help="See step 3, 'failed', for the reason.")
    if total:
        checked = sum(1 for x in df()["audit"] if x)
        st.caption(f"Websites checked: {checked} of {total}")
        st.progress(checked / total)
        done = counts.get("sent", 0) + counts.get("skipped", 0)
        st.caption(f"Leads finished (sent or skipped): {done} of {total}")
        st.progress(done / total)
    st.divider()
st.sidebar.caption("Email writers ready: " + ", ".join(
    w.split(" ", 1)[1].replace("AI with ", "").replace(" (free, no AI)", "") for w in WRITERS if writer_ready(w)))
if not (ai_available() or deepseek_available()):
    st.sidebar.info("No AI key yet, so emails use the free template mode.")
if check_settings():
    st.sidebar.warning("Email login not set in .env, so sending is off.")

# ---------------- Dashboard (switch in the side panel) ----------------
if SHOW_DASH:
    st.header(":material/monitoring: Campaign dashboard" + (" (test campaign)" if TEST_MODE else ""), anchor=False)
    if not len(df()):
        st.info("No leads yet. Add your leads in step 1 to see your dashboard.")
    else:
        d = df()
        pri_d = add_priority(d)
        st.caption("Turn off 📊 Dashboard in the side panel to go back to the steps.")
        left, right = st.columns(2)
        with left:
            st.subheader("How far your campaign has got")
            st.caption("Number of leads that reached each step.")
            st.altair_chart(charts.hbar(charts.funnel_data(d), "Stage", "Leads", "Leads",
                                        sort=None), width="stretch")
        with right:
            st.subheader("Which leads matter")
            st.caption("Priority of every lead (step 2 explains why).")
            order = [PRI_IMPORTANT, PRI_MAYBE, PRI_NOT, PRI_NOT_CHECKED]
            pc = pri_d["priority"].value_counts()
            pdata = pd.DataFrame({"Priority": order, "Leads": [int(pc.get(o, 0)) for o in order]})
            st.altair_chart(charts.hbar(pdata, "Priority", "Leads", "Leads", highlight=PRI_IMPORTANT,
                                        sort=order), width="stretch")

        st.subheader("Most common website problems")
        st.caption("How many checked businesses have each problem. These are your best selling points.")
        prob = charts.problems_data(d)
        if len(prob):
            st.altair_chart(charts.hbar(prob, "Problem", "Leads", "Businesses with this problem"),
                            width="stretch")
            with st.expander("See as a table"):
                st.dataframe(prob, hide_index=True, width="stretch")
        else:
            st.info("Check some websites in step 1 or 2 to see this chart.")
    st.stop()  # dashboard view: don't show the steps below

show_flash()  # result of the last button you clicked


# ---------------- Shared actions (used by the one-click button and the manual buttons) ----------------
def run_import(raw: pd.DataFrame, mapping: dict) -> list:
    """Adds the sheet's rows to the campaign. Returns the new rows' index labels."""
    from collections import Counter
    existing = set(df()["email"].str.lower()) if len(df()) else set()
    dnc = storage.load_dnc()
    if not TEST_MODE:
        dnc = dnc | storage.load_sent_history()  # never email the same business twice across campaigns
    new_rows, bad, dup = [], 0, 0
    next_id = int(pd.to_numeric(df()["id"], errors="coerce").max() or 0) + 1 if len(df()) else 1
    for _, r in raw.iterrows():
        row = {f: (str(r[mapping[f]]).strip() if mapping[f] != "(none)" else "") for f in storage.FIELDS}
        email = row["email"].split(",")[0].split(";")[0].strip()
        row["email"] = email
        if not storage.valid_email(email):
            bad += 1
            continue
        if TEST_MODE and email.lower() in existing and email.lower().endswith("@gmail.com"):
            # Test mode: give repeated Gmail addresses a +tag so every row imports.
            user = email.split("@")[0].split("+")[0]
            n = 2
            while f"{user}+test{n}@gmail.com".lower() in existing:
                n += 1
            email = row["email"] = f"{user}+test{n}@gmail.com"
        if email.lower() in existing or email.lower() in dnc:
            dup += 1
            continue
        existing.add(email.lower())
        row.update(id=next_id, status="new", need_score="", need_label="", issues_summary="", audit="",
                   subject="", body="", sent_at="", error="")
        next_id += 1
        new_rows.append(row)
    # A name shared by many rows (e.g. your team's names in an "Owner" column) isn't the client's.
    names = Counter(r["contact_name"].strip().lower() for r in new_rows if r["contact_name"].strip())
    shared = {n for n, k in names.items() if k >= 3 and k >= 0.2 * len(new_rows)}
    for r in new_rows:
        if r["contact_name"].strip().lower() in shared:
            r["contact_name"] = ""
    start = len(df())
    st.session_state.df = storage.as_mixed(
        pd.concat([df(), pd.DataFrame(new_rows, columns=storage.COLUMNS)], ignore_index=True)[storage.COLUMNS])
    save()
    flash(f"Imported {len(new_rows)} leads (skipped {bad} without a valid email and {dup} duplicates, "
          "do-not-contact, or already emailed before)."
          + (f"\n\nThe names {', '.join(sorted(shared))} appear on many rows, so they look like your "
             "team's names, not the clients'. Those emails will start with \"Hi there\"." if shared else "")
          + ("\n\n🧪 Repeated Gmail addresses got a +test number (you+test2@gmail.com, …). "
             "Gmail delivers them all to your normal inbox." if TEST_MODE and new_rows else ""))
    return list(range(start, len(st.session_state.df)))


def run_checks(ids: list, bar) -> None:
    """Checks the websites of the given leads (8 at a time)."""
    failed = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(audit_website, df().at[i, "website"]): i for i in ids}
        for k, fut in enumerate(as_completed(futures), 1):
            i = futures[fut]
            try:
                a = fut.result()
                sc = need_score(a)
                set_row(i, audit=json.dumps(a), issues_summary=summarize(a), need_score=sc,
                        need_label=need_label(sc), status="audited", error="")
            except Exception as e:  # keep going if one site misbehaves
                set_row(i, error=f"Website check failed: {e}")
                failed.append(df().at[i, "company"] or df().at[i, "website"])
            bar.progress(k / len(ids), text=f"Checking websites… {k} of {len(ids)}")
            if k % 5 == 0:
                save()
    save()
    flash(f"Websites checked: {len(ids) - len(failed)} of {len(ids)}.")
    if failed:
        flash(f"{len(failed)} websites could not be checked ({', '.join(failed[:5])}). "
              "Try again from step 2.", "warning")


def pick_for_writing(allowed: set | None) -> list:
    """Checked leads waiting for an email, most important first."""
    if not len(df()):
        return []
    pri_all = add_priority(df())
    mask = pri_all["status"] == "audited"
    if allowed:
        mask &= pri_all["priority"].isin(allowed)
    pts = pri_all["priority_points"]
    return sorted(pri_all.index[mask], key=lambda i: -pts[i])


def run_writes(ids: list, writer: str, bar) -> None:
    """Writes one email per lead with the chosen writer."""
    client = None
    if writer == W_CLAUDE:
        import anthropic
        client = anthropic.Anthropic()
    leads = {i: df().loc[i].to_dict() for i in ids}  # read here: worker threads can't use session_state
    failed = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(lambda i, l: (i, write_with(writer, l, json.loads(l["audit"]), client)), i, l)
                for i, l in leads.items()]
        for k, fut in enumerate(as_completed(futs), 1):
            try:
                i, em = fut.result()
                set_row(i, subject=em.subject, body=em.body, status="drafted", error="")
            except Exception as e:
                failed.append(str(e)[:150])
            bar.progress(k / len(ids), text=f"Writing emails… {k} of {len(ids)}")
    save()
    flash(f"Emails written: {len(ids) - len(failed)} of {len(ids)}. Nothing has been sent yet. "
          "Next: step 3, Review & approve.")
    if failed:
        flash(f"{len(failed)} emails could not be written. First error: {failed[0]}", "error")


WHO = {"⭐ Important only": {PRI_IMPORTANT}, "⭐ Important + 🤔 Maybe": {PRI_IMPORTANT, PRI_MAYBE},
       "Everyone checked": None}


def writer_picker(key: str) -> str:
    """Radio to choose Template / Claude / DeepSeek (shared choice across the app)."""
    if "writer_choice" not in st.session_state:
        st.session_state.writer_choice = default_writer()
    wkey = f"writer_{key}"
    st.session_state[wkey] = st.session_state.writer_choice  # same choice everywhere

    def _remember():
        st.session_state.writer_choice = st.session_state[wkey]

    w = st.radio("Write emails with", WRITERS, key=wkey, horizontal=True, on_change=_remember,
                 format_func=lambda x: x + ("" if writer_ready(x) else "  (no key)"),
                 help="Template: free. Claude: best quality, about 1-3 cents per email. "
                      "DeepSeek: cheap; lead details are sent to DeepSeek's servers.")
    if w == W_CLAUDE:
        st.caption(f"Model: {MODEL}")
    elif w == W_DEEPSEEK:
        st.caption(f"Model: {deepseek_model()} · lead details are sent to DeepSeek's servers.")
    if not writer_ready(w):
        key_name = "ANTHROPIC_API_KEY" if w == W_CLAUDE else "DEEPSEEK_API_KEY"
        st.error(f"No valid {key_name} in your .env file. Choose Template, or add the key and restart the app.")
    return w


STEPS = [":material/upload_file: 1. Add leads", ":material/star: 2. Leads",
         ":material/rate_review: 3. Review & approve", ":material/send: 4. Send", ":material/history: History",
         ":material/settings: Settings"]


def _remember_step():
    st.session_state.last_step = st.session_state.step


# Stay on the step you're working in after every button click (and jump when asked to).
if "goto_step" in st.session_state:
    st.session_state.step = st.session_state.last_step = st.session_state.pop("goto_step")
tabs = st.tabs(STEPS, key="step", on_change=_remember_step,
               default=None if "step" in st.session_state else st.session_state.get("last_step", STEPS[0]))

# ---------------- 1. Add leads (one click: import → check → priority → write) ----------------
with tabs[0]:
    st.header(":material/upload_file: Add your leads", anchor=False)
    st.write("Upload your sheet and press **one button**. The tool imports the leads, checks every "
             "website, works out who matters most, and writes their emails. **Nothing is sent** until "
             "you approve it in step 3.")
    up = st.file_uploader("Excel (.xlsx) or CSV file", type=["xlsx", "xls", "csv"])
    if up:
        if up.name.lower().endswith(".csv"):
            raw = pd.read_csv(up, dtype=str)
        else:
            xls = pd.ExcelFile(up)
            sheet = st.selectbox("Sheet", xls.sheet_names) if len(xls.sheet_names) > 1 else xls.sheet_names[0]
            raw = pd.read_excel(xls, sheet_name=sheet, dtype=str)
        raw = raw.fillna("")

        guess = storage.guess_mapping(list(raw.columns))
        options = ["(none)"] + list(raw.columns)
        labels = {"company": "Company name", "website": "Website address", "email": "Email address",
                  "contact_name": "Owner / contact name", "phone": "Phone number",
                  "notes": "Fit / website condition / notes"}
        found = ", ".join(f"{labels[f]} → *{guess[f]}*" for f in storage.FIELDS if f in guess)
        st.write(f"Found **{len(raw)} rows**. Columns matched: {found or 'none'}.")
        with st.expander("Check or fix the column matching", expanded="email" not in guess):
            st.dataframe(raw.head(5), width="stretch")
            mapping, cols = {}, st.columns(3)
            for k, f in enumerate(storage.FIELDS):
                default = options.index(guess[f]) if f in guess else 0
                mapping[f] = cols[k % 3].selectbox(labels[f], options, index=default, key=f"map_{f}")

        c1, c2 = st.columns([1, 1])
        with c1:
            who = st.radio("Write emails for", list(WHO) + ["Don't write yet"], index=1,
                           help="Important and Maybe are decided automatically. See step 2 for the reasons.")
        with c2:
            writer = writer_picker("w1")

        if mapping["email"] == "(none)":
            st.error("Please choose which column holds the email address (open 'Check or fix the column matching').")
        elif st.button("⚡ Import, check & write", type="primary", disabled=not writer_ready(writer),
                       width="stretch"):
            with st.status("Working on your leads…", expanded=True) as status:
                st.write("📥 Importing leads…")
                new_ids = run_import(raw, mapping)
                if new_ids:
                    st.write(f"🔍 Checking {len(new_ids)} websites (about {max(1, len(new_ids) // 8 * 15 // 60)} min)…")
                    run_checks(new_ids, st.progress(0.0))
                    if who != "Don't write yet":
                        todo = [i for i in pick_for_writing(WHO[who]) if i in set(new_ids)]
                        if todo:
                            st.write(f"✍️ Writing {len(todo)} emails…")
                            run_writes(todo, writer, st.progress(0.0))
                        else:
                            flash("No new leads matched your choice, so no emails were written. "
                                  "See step 2 for the reasons.", "info")
                status.update(label="Done! Next: step 3, Review & approve", state="complete")
            if any(st.session_state.df["status"] == "drafted"):
                st.session_state.goto_step = STEPS[2]  # take you straight to the emails to review
            st.rerun()

    if len(df()):
        st.divider()
        st.caption(f"This campaign has {len(df())} leads. See them all in ⭐ 2. Leads.")

# ---------------- 2. Leads: priority + anything still waiting ----------------
with tabs[1]:
    st.header(":material/star: Your leads, most important first", anchor=False)
    if not len(df()):
        st.info("No leads yet. Add your sheet in step 1, Add leads.")
    else:
        # Anything still waiting (for example from an earlier import, or a failed check)?
        waiting_check = df().index[df()["status"] == "new"].tolist()
        if waiting_check:
            st.warning(f"⏳ {len(waiting_check)} websites haven't been checked yet.")
            n = st.number_input("How many to check now", 1, len(waiting_check), min(len(waiting_check), 25))
            if st.button("🔍 Check these websites"):
                run_checks(waiting_check[: int(n)], st.progress(0.0))
                st.rerun()

        with st.expander("Write emails for leads that don't have one yet", icon=":material/edit_note:"):
            who2 = st.radio("For", list(WHO), index=1, horizontal=True, key="who2")
            todo2 = pick_for_writing(WHO[who2])
            w2 = writer_picker("w2")
            st.write(f"**{len(todo2)}** leads match.")
            if todo2 and writer_ready(w2):
                n2 = st.number_input("How many to write now", 1, len(todo2), min(len(todo2), 10))
                if st.button("✍️ Write emails", type="primary"):
                    run_writes(todo2[: int(n2)], w2, st.progress(0.0))
                    st.rerun()

        pri = add_priority(df())
        pri = pri[pri["status"].isin(["new", "audited", "drafted", "approved"])]
        c = pri["priority"].value_counts()
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("⭐ Important", int(c.get(PRI_IMPORTANT, 0)), border=True, help="Email these first.")
        m2.metric("🤔 Maybe", int(c.get(PRI_MAYBE, 0)), border=True, help="Take a quick look yourself.")
        m3.metric("⛔ Not important", int(c.get(PRI_NOT, 0)), border=True, help="Usually skip.")
        m4.metric("⏳ Not checked", int(c.get(PRI_NOT_CHECKED, 0)), border=True)
        with st.expander("How is priority decided?"):
            st.markdown(
                "- **Website problems:** more serious problems mean a stronger reason to contact them.\n"
                "- **Big brand or franchise:** national chains usually have their own marketing team.\n"
                "- **Email quality:** a personal address (john@...) beats a general inbox (info@...).\n"
                "- **Your sheet:** a \"Fit\" or notes column saying *right size / good fit* raises priority.\n"
                "- **Warning signs:** a dead website, or one we couldn't check, is capped at Maybe.")
        show = st.radio("Show", ["All", PRI_IMPORTANT, PRI_MAYBE, PRI_NOT, PRI_NOT_CHECKED], horizontal=True)
        view_df = pri if show == "All" else pri[pri["priority"] == show]
        view_df = view_df.assign(_o=view_df["priority"].map(PRI_ORDER),
                                 state=view_df["status"].map({"new": "Not checked", "audited": "No email yet",
                                                              "drafted": "To review", "approved": "Approved"}))
        view_df = view_df.sort_values(["_o", "priority_points"], ascending=[True, False])
        st.dataframe(view_df[["priority", "company", "state", "website", "why"]], width="stretch", hide_index=True,
                     column_config={"priority": "Priority", "company": "Company", "state": "Email",
                                    "website": st.column_config.LinkColumn("Website"),
                                    "why": st.column_config.TextColumn("Why", width="large")})

        ids = view_df.index.tolist()
        if ids:
            pick = st.selectbox("See one lead in detail", ids, format_func=lambda i: f"{view_df.at[i, 'priority']}  "
                                f"{view_df.at[i, 'company'] or view_df.at[i, 'website']}")
            r = view_df.loc[pick]
            st.markdown(f"**{r['priority']}  {r['company']}** · [{r['website']}]({r['website']}) · {r['email']}")
            for reason in r["why_list"]:
                st.markdown(f"- {reason}")
            if r["audit"]:
                rk = rank_issues(r.to_dict(), json.loads(r["audit"]))
                if rk["issues"]:
                    st.markdown(f"**Website problems, most important first for a {rk['kind']}:**")
                    for n_, it in enumerate(rk["issues"], 1):
                        st.markdown(f"{n_}. **{it['title']}**" + (f": {it['why_for_them']}" if it["why_for_them"] else ""))
            if r["status"] in ("new", "audited", "drafted", "approved"):
                if st.button("⏭️ Skip this lead (don't email it)"):
                    set_row(r.name, status="skipped", error="Skipped from Priority tab")
                    save(); flash(f"Skipped {r['company']}. It won't be emailed.", "info"); st.rerun()

# ---------------- 3. Review ----------------
with tabs[2]:
    st.header(":material/rate_review: Review, edit and approve", anchor=False)
    st.write("Nothing is sent until you approve it. Edit anything you like.")
    drafts_all = df().index[df()["status"] == "drafted"].tolist()
    if drafts_all:
        rw_all = st.session_state.get("writer_choice", default_writer())
        rw_all = rw_all if writer_ready(rw_all) else W_TEMPLATE
        if st.button(f"🔄 Rewrite all {len(drafts_all)} drafts", help="Use this after changing ⚙️ Settings "
                     "(signature, company intro…) so every draft uses the latest information. "
                     "Approved and sent emails are not touched."):
            bar_all = st.progress(0.0)
            run_writes(drafts_all, rw_all, bar_all)
            st.rerun()
    view = st.radio("Show", ["drafted", "approved", "skipped", "sent", "failed"], horizontal=True)
    rows = df().index[df()["status"] == view].tolist()
    st.write(f"{len(rows)} emails")
    page_size = 10
    pages = max(1, (len(rows) + page_size - 1) // page_size)
    page = st.number_input("Page", 1, pages, 1) if pages > 1 else 1
    sender = None if check_settings() else smtp_settings()   # the Gmail account that sends
    sender_label = f"{sender['from_name']} <{sender['user']}>" if sender else ":red[email login not set in .env]"
    for i in rows[(page - 1) * page_size: page * page_size]:
        r = df().loc[i]
        with st.expander(f"{r['need_label']} {r['company'] or r['website']}  →  {r['email']}",expanded=(view == "drafted")):
            # ---- Who it goes to, who it's from, and quick ways to check it yourself ----
            ks, kb = widget_keys(i, r)
            with st.container(border=True, horizontal=True, vertical_alignment="center"):
                who = ":orange[your own test address]" if TEST_MODE else ":red[REAL client]"
                st.markdown(f":material/outgoing_mail: **To:** `{r['email']}` · {who}  \n"
                            f":material/account_circle: **From:** {sender_label}"
                            + (f"  \n:material/visibility_off: **BCC:** {', '.join(parse_bcc(profile.get('bcc', '')))}"
                               if parse_bcc(profile.get("bcc", "")) else ""))
                if r["website"]:
                    site = r["website"] if r["website"].startswith("http") else "https://" + r["website"]
                    st.link_button("Open website", site, icon=":material/open_in_new:",
                                   help="Check the problems yourself before approving.")
                if st.button("Send preview to me", key=f"pv_{i}", icon=":material/forward_to_inbox:",
                             disabled=sender is None,
                             help="Sends this exact email to YOUR inbox so you can see it as the client will. "
                                  "It is NOT sent to the client."):
                    try:
                        cur_subj = st.session_state.get(ks, r["subject"])
                        cur_body = st.session_state.get(kb, r["body"])
                        note = (f"PREVIEW ONLY: this email would go to {r['email']} ({r['company']}). "
                                "It has NOT been sent to them.\n" + "-" * 40 + "\n\n")
                        send_email(sender["user"], f"[PREVIEW] {cur_subj}", note + add_footer(cur_body, profile))
                        flash(f"Preview sent to your inbox ({sender['user']}). The client did NOT receive anything.")
                    except Exception as e:
                        flash(f"Preview NOT sent: {e}", "error")
                    st.rerun()
            left, right = st.columns([1, 2])
            with left:
                st.markdown(f"**Website:** {r['website']}  \n**Contact:** {r['contact_name']}  \n"
                            f"**Phone:** {r['phone']}  \n**Sheet notes:** {r['notes']}")
                if r["audit"]:
                    rk = rank_issues(r.to_dict(), json.loads(r["audit"]))
                    if any(it["key"] in ("down", "error") for it in rk["issues"]):
                        st.warning("This email says their website isn't working. Click **Open website** and "
                                   "check it yourself first: a site can fail from far away but work fine for local visitors.",
                                   icon=":material/travel_explore:")
                    st.markdown(f"**Problems, most important first** (for a {rk['kind']}):")
                    for n_, it in enumerate(rk["issues"], 1):
                        st.markdown(f"{n_}. `{it['severity']}` **{it['title']}**: {it['why_for_them'] or it['detail']}")
                    st.caption(f"Template email style: {STYLE_LABELS[choose_style(r.to_dict(), json.loads(r['audit']))]}")
                if r["error"]:
                    if str(r["error"]).startswith(("Rewritten", "Skipped from")):
                        st.info(r["error"])
                    else:
                        st.error(r["error"])
            with right:
                subj = st.text_input("Subject", r["subject"], key=ks)
                body = st.text_area("Email", r["body"], height=300, key=kb)
                st.caption("This footer is added automatically when sent:")
                st.code(add_footer("", profile).strip(), language=None)
                if view in ("drafted", "skipped", "failed", "approved"):
                    b1, b2, b3 = st.columns(3)
                    if view != "approved" and b1.button("✅ Approve", key=f"a_{i}"):
                        prob = email_problem(subj, body)
                        if prob:
                            st.error(prob)
                        else:
                            set_row(i, subject=subj, body=body, status="approved", error="")
                            save(); flash(f"Approved the email to {r['company'] or r['email']}. "
                                          "It will go out when you press Send in step 4 (Send)."); st.rerun()
                    if view == "approved" and b1.button("↩️ Back to drafts", key=f"u_{i}"):
                        set_row(i, subject=subj, body=body, status="drafted")
                        save(); flash(f"Moved {r['company'] or r['email']} back to drafts. It won't be sent.", "info"); st.rerun()
                    if view != "skipped" and b2.button("⏭️ Skip", key=f"k_{i}"):
                        set_row(i, status="skipped"); save()
                        flash(f"Skipped {r['company'] or r['email']}. It won't be emailed.", "info"); st.rerun()
                    rw = st.session_state.get("writer_choice", default_writer())
                    rw = rw if writer_ready(rw) else W_TEMPLATE
                    if b3.button("🔄 Rewrite (" + rw.split(" ", 1)[1].replace("AI with ", "").replace(" (free, no AI)", "") + ")",
                                 key=f"r_{i}", help="Uses the writer chosen in step 1 or 2."):
                        try:
                            with st.spinner("Rewriting..."):
                                audit = json.loads(r["audit"]) if r["audit"] else {"issues": []}
                                em = write_with(rw, r.to_dict(), audit)
                            set_row(i, subject=em.subject, body=em.body, status="drafted", error="")
                            save(); flash(f"Rewrote the email to {r['company'] or r['email']}. Please read it again.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Rewrite failed: {e}")

    if view == "drafted" and rows:
        st.divider()
        shown = rows[(page - 1) * page_size: page * page_size]
        sure = st.checkbox(f"I have read all {len(shown)} emails on this page and want to approve them")
        if st.button("Approve all on this page", disabled=not sure):
            blocked = 0
            for i in shown:
                ks, kb = widget_keys(i, df().loc[i])
                subj = st.session_state.get(ks, df().at[i, "subject"])
                body = st.session_state.get(kb, df().at[i, "body"])
                if email_problem(subj, body):
                    blocked += 1
                    continue
                set_row(i, subject=subj, body=body, status="approved")
            save()
            flash(f"Approved {len(shown) - blocked} emails. They will go out when you press Send in step 4 (Send).")
            if blocked:
                flash(f"{blocked} emails were NOT approved because they still have a problem "
                      "(for example \"Your Name\" in the signature).", "warning")
            st.rerun()

# ---------------- 4. Send ----------------
with tabs[3]:
    st.header(":material/send: Send approved emails", anchor=False)
    err = check_settings()
    if err:
        st.error(err + " See README.md, step 4.")
    else:
        s = smtp_settings()
        st.write(f"Sending from **{s['from_name']} <{s['user']}>** via {s['host']}")

        with st.expander("Send a test email to yourself first (recommended)"):
            test_to = st.text_input("Your email", s["user"])
            if st.button("Send test"):
                try:
                    send_email(test_to, "Test from Acme Outreach",
                               add_footer("This is a test. If you see it, sending works!", profile))
                    st.success(f"Test email SENT to {test_to}. Check your inbox (and spam folder).", icon="✅")
                    st.toast("Test email sent", icon="✅")
                except Exception as e:
                    st.error(f"Test email NOT sent: {e}", icon="❌")

        approved = df().index[df()["status"] == "approved"].tolist()
        # Count today's emails across all campaigns, so a new campaign can't reset the daily limit
        sent_today = max(sum(1 for v in df()["sent_at"] if str(v).startswith(datetime.date.today().isoformat())),
                         storage.sent_today_count(TEST_MODE))
        st.write(f"**{len(approved)}** approved emails waiting. Already sent today: **{sent_today}**.")
        c1, c2 = st.columns(2)
        daily_cap = c1.number_input("Daily limit (protects your account from spam blocks)", 1, 500,
                                    int(os.getenv("DAILY_LIMIT", "40")))
        delay = c2.number_input("Seconds to wait between emails", 10, 600,
                                int(os.getenv("SEND_DELAY_SECONDS", "60")))
        can_send = max(0, int(daily_cap) - sent_today)
        n = min(len(approved), can_send)
        if approved and n == 0:
            st.info("Daily limit reached. Come back tomorrow.")
        probs = setup_problems(profile)
        if n and probs and TEST_MODE:
            st.warning("Test mode: sending allowed, but fix these in ⚙️ Settings before real clients:\n\n" +
                       "\n".join(f"- {p}" for p in probs))
        if n and probs and not TEST_MODE:
            st.error("Before sending to clients, fix these in ⚙️ Settings:\n\n" +
                     "\n".join(f"- {p}" for p in probs))
        elif n:
            st.write(f"This run will send **{n}** emails, taking about {n * delay // 60} minutes. "
                     "Keep this window open while it runs.")
            if TEST_MODE:
                confirm = st.checkbox(f"Yes, send {n} emails now")
            else:
                st.error(f"🔴 **REAL clients.** These {n} businesses will receive your email. "
                         "This can't be undone.")
                st.dataframe(df().loc[approved[:n], ["company", "email", "subject"]], hide_index=True,
                             width="stretch", column_config={"company": "Business", "email": "Email",
                                                            "subject": "Subject"})
                typed = st.text_input("Type SEND (in capitals) to confirm", key="confirm_real_send")
                confirm = typed.strip() == "SEND"
            if st.button("🚀 Send", type="primary", disabled=not confirm):
                dnc = storage.load_dnc()
                already = set(df().loc[df()["status"] == "sent", "email"].str.lower())
                if not TEST_MODE:
                    already |= storage.load_sent_history()  # emailed in an earlier campaign
                bar = st.progress(0.0)
                log = st.empty()
                sent_ok, sent_fail, sent_skip = [], [], []
                for k, i in enumerate(approved[:n]):
                    r = df().loc[i]
                    to = r["email"].strip()
                    allowed = [s["user"]] + [e for e in os.getenv("TEST_EMAILS", "").split(",") if e.strip()]
                    if TEST_MODE and not any(is_own_address(to, a) for a in allowed):
                        set_row(i, status="skipped", error="Test mode: only sends to your own email")
                        sent_skip.append(to)
                    elif to.lower() in dnc or to.lower() in already:
                        set_row(i, status="skipped", error="Do-not-contact or already emailed")
                        sent_skip.append(to)
                    else:
                        try:
                            send_email(to, r["subject"], add_footer(r["body"], profile),
                                       bcc=parse_bcc(profile.get("bcc", "")))
                            set_row(i, status="sent", sent_at=datetime.datetime.now().isoformat(timespec="seconds"),
                                    error="")
                            already.add(to.lower())
                            storage.log_send(to, r["company"], TEST_MODE, r["subject"])  # daily limit + never-twice list
                            sent_ok.append(to)
                            log.write(f"✅ Sent to {to}  ({k + 1} of {n})")
                        except Exception as e:
                            set_row(i, status="failed", error=str(e))
                            sent_fail.append(to)
                            log.write(f"❌ Failed: {to}: {e}")
                    save()
                    bar.progress((k + 1) / n, text=f"{k + 1}/{n}")
                    if k + 1 < n:
                        time.sleep(delay + random.randint(0, 15))
                flash(f"Sending finished: {len(sent_ok)} emails SENT successfully.")
                if sent_fail:
                    flash(f"{len(sent_fail)} emails FAILED: {', '.join(sent_fail[:5])}. "
                          "See step 3, 'failed', for the reason.", "error")
                if sent_skip:
                    flash(f"{len(sent_skip)} emails were skipped (do-not-contact, already emailed, "
                          "or not your address in test mode).", "warning")
                st.rerun()

# ---------------- History: everyone emailed + past campaigns ----------------
with tabs[4]:
    st.header(":material/history: History", anchor=False)
    st.caption("Everything you've sent and every past campaign, so nobody is ever emailed twice."
               + (" (Test mode: showing practice sends only.)" if TEST_MODE else ""))

    sent_all = storage.all_sent(TEST_MODE, current=df())
    st.subheader(f"Everyone you've emailed · {len(sent_all)}", anchor=False)
    if not len(sent_all):
        st.info("Nobody has been emailed yet.")
    else:
        st.caption("The tool will never email these addresses again, in this campaign or any future one.")
        q = st.text_input("Search", placeholder="Type a business name or email", key="hist_search",
                          label_visibility="collapsed")
        shown_sent = sent_all
        if q.strip():
            ql = q.strip().lower()
            shown_sent = sent_all[sent_all["Business"].astype(str).str.lower().str.contains(ql, regex=False)
                                  | sent_all["Email"].astype(str).str.lower().str.contains(ql, regex=False)]
        st.dataframe(shown_sent, hide_index=True, width="stretch",
                     column_config={"Sent on": st.column_config.TextColumn("Sent on", width="small")})
        buf = io.BytesIO()
        sent_all.to_excel(buf, index=False)
        st.download_button("Download this list (Excel)", buf.getvalue(), "_emailed.xlsx",
                           icon=":material/download:")

    st.divider()
    summaries = storage.archive_summaries(TEST_MODE)
    st.subheader(f"Past campaigns · {len(summaries)}", anchor=False)
    if not summaries:
        st.info("No past campaigns yet. When you start a new campaign (Campaign menu in the side panel), "
                "the current one appears here.")
    for sm in summaries:
        with st.expander(f"{sm['label']}  ·  {sm['leads']} leads · {sm['sent']} sent · "
                         f"{sm['drafted']} drafts · {sm['approved']} approved", icon=":material/folder:"):
            old = storage._archive_rows(sm["name"])
            st.dataframe(old[["company", "email", "status", "sent_at", "subject"]], hide_index=True,
                         width="stretch", column_config={"company": "Business", "email": "Email",
                                                         "status": "Status", "sent_at": "Sent on",
                                                         "subject": "Subject"})
            c1, c2 = st.columns(2)
            ob = io.BytesIO()
            old.drop(columns=["audit"]).to_excel(ob, index=False)
            c1.download_button("Download (Excel)", ob.getvalue(), f"{sm['name']}.xlsx",
                               icon=":material/download:", key=f"dl_{sm['name']}", width="stretch")
            if c2.button("Reopen this campaign", key=f"open_{sm['name']}", icon=":material/history:",
                         width="stretch", help="Makes it your working campaign again. The current one is "
                                               "saved here first, so nothing is lost."):
                storage.open_archive(sm["name"], test=TEST_MODE)
                st.session_state.df = storage.load_campaign(test=TEST_MODE)
                flash(f"Reopened \"{sm['label']}\". Your previous campaign was saved to History first.")
                st.rerun()

# ---------------- Settings ----------------
with tabs[5]:
    st.header(":material/settings: Your company info (used in every email)", anchor=False)
    with st.form("profile"):
        p = {
            "company_name": st.text_input("Company name", profile["company_name"]),
            "intro_line": st.text_input(
                "One-line intro used in EVERY email (after the problems)", profile.get("intro_line", ""),
                placeholder="founded by a team of experienced engineers and designers",
                help="Keep it short and 100% true. Leave empty to not mention it."),
            "proof_line": st.text_input(
                "Credibility sentence, right after the Acme Agency sentence (optional)", profile.get("proof_line", ""),
                placeholder="We work with clients across the US in sectors including real estate, private equity and more.",
                help="One short, 100% true sentence. Leave empty to leave it out."),
            "help_block": st.text_area(
                "\"How we can help\" section added to EVERY email (optional)", profile.get("help_block", ""),
                height=130, help="Appears after the client's specific fixes, before the closing question. "
                                 "Use \"- \" for bullet points. Leave empty to leave it out."),
            "company_about": st.text_area("About the company (2-3 sentences)", profile["company_about"]),
            "services": st.text_area("Services to pitch", profile["services"], height=140),
            "signature": st.text_area("Email signature", profile["signature"], height=120),
            "physical_address": st.text_input("Company physical address (required by US law)",
                                              profile["physical_address"]),
            "bcc": st.text_input(
                "BCC every sent email to (e.g. your co-founder)", profile.get("bcc", ""),
                placeholder="cofounder@example.com",
                help="They get a hidden copy of every email sent to a client. The client can't see it. "
                     "Separate several addresses with commas. Leave empty for no BCC."),
        }
        if st.form_submit_button("Save"):
            storage.save_profile(p)
            flash("Settings saved. New emails will use them.")
            st.rerun()

    st.header("Do-not-contact list")
    st.caption("Add anyone who replies \"no thanks\", \"unsubscribe\" or asks not to be contacted. "
               "They'll never be emailed again.")
    dnc_text = st.text_area("One email per line", "\n".join(sorted(storage.load_dnc())), height=120)
    if st.button("Save do-not-contact list"):
        storage.save_dnc(dnc_text.splitlines())
        st.success("Saved.")

    st.header("Export / reset")
    if len(df()):
        out = io.BytesIO()
        df().drop(columns=["audit"]).to_excel(out, index=False)
        st.download_button("Download campaign as Excel", out.getvalue(), "_campaign.xlsx")
    if st.checkbox("I want to clear this whole campaign and start fresh"):
        st.caption("A copy is saved in the archive first (see the Campaign menu in the side panel), "
                   "so nothing is lost.")
        if st.button("Archive and clear campaign", type="secondary"):
            saved = storage.archive_campaign(f"cleared {datetime.date.today():%d %b %Y}", test=TEST_MODE)
            st.session_state.df = storage.load_campaign(test=TEST_MODE)
            flash(f"Campaign cleared. A copy was saved in the archive as \"{saved}\"." if saved
                  else "The campaign was already empty.", "info")
            st.rerun()
