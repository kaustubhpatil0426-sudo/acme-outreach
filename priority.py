"""
Decides which leads are worth emailing first: Important / Maybe / Not important,
with plain-English reasons so you can see WHY.
"""
import json
from collections import Counter
from urllib.parse import urlparse

GENERIC_INBOXES = {"info", "contact", "office", "admin", "hello", "sales", "support", "service",
                   "team", "enquiries", "inquiries", "mail", "frontdesk", "reception", "help"}
NO_REPLY = ("noreply", "no-reply", "donotreply", "do-not-reply")

IMPORTANT, MAYBE, NOT_IMPORTANT, NOT_CHECKED = "⭐ Important", "🤔 Maybe", "⛔ Not important", "⏳ Not checked yet"
ORDER = {IMPORTANT: 0, MAYBE: 1, NOT_CHECKED: 2, NOT_IMPORTANT: 3}


def domain_of(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    host = urlparse(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def domain_counts(df) -> Counter:
    """How many leads share each website domain (a sign of a chain / franchise)."""
    return Counter(domain_of(u) for u in df["website"] if domain_of(u))


def lead_priority(row: dict, counts: Counter) -> tuple[str, int, list[str]]:
    """Returns (label, points, reasons). Higher points = more important."""
    if not row.get("audit"):
        return NOT_CHECKED, -1, ["Website not checked yet (use step 1 or the button in step 2)."]

    audit = json.loads(row["audit"])
    reasons, cap = [], None
    try:
        need = int(float(row.get("need_score") or 0))
    except ValueError:
        need = 0
    points = need

    # 1. How much their website needs us
    titles = [i["title"] for i in audit.get("issues", [])]
    if audit.get("blocked"):
        reasons.append("❔ We couldn't check their website (it blocks robots). Look at it yourself.")
        cap = MAYBE
    elif any(t.startswith("Website is down") for t in titles):
        reasons.append("⚠️ Website is down. They may have closed, so check Google Maps before emailing.")
        cap = MAYBE
    elif need >= 40:
        reasons.append(f"✅ Website has serious problems (need score {need}/100), so there's a clear reason to contact them.")
    elif need >= 20:
        reasons.append(f"✅ Website has some problems (need score {need}/100).")
    else:
        reasons.append(f"➖ Website is already in decent shape (need score {need}/100), so they may not need us.")

    # 2. Big brand / franchise? They usually have in-house teams or big agencies.
    url = row.get("website", "")
    dom = domain_of(url)
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower()
    path = urlparse(url if "://" in url else "https://" + url).path.lower()
    chain_signs = []
    if counts.get(dom, 0) > 1:
        chain_signs.append(f"{counts[dom]} leads share the same website")
    if "/locations/" in path or "/location/" in path:
        chain_signs.append("the website has a 'locations' section")
    if host and not host.startswith("www.") and host.count(".") >= 2 and not host.endswith((".co.uk", ".com.au")):
        chain_signs.append("it uses a regional sub-site")
    if "®" in row.get("company", "") or "™" in row.get("company", ""):
        chain_signs.append("the name is a registered brand")
    if chain_signs:
        points -= 40
        reasons.append("⛔ Looks like a big brand or franchise (" + ", ".join(chain_signs) +
                       "). They usually have their own marketing team.")

    # 3. Will the email reach a real decision-maker?
    email = (row.get("email") or "").lower()
    local = email.split("@")[0].split("+")[0]
    if any(n in local for n in NO_REPLY):
        reasons.append("⛔ The email is a no-reply address, so nobody will read it.")
        return NOT_IMPORTANT, -100, reasons
    if local in GENERIC_INBOXES:
        points -= 5
        reasons.append(f"➖ General inbox ({local}@) may not reach the owner.")
    else:
        points += 10
        reasons.append("✅ Email looks like a personal address, so it's more likely to reach a real person.")

    # 4. What your own sheet says
    notes = (row.get("notes") or "").lower()
    if any(w in notes for w in ("right size", "good fit", "great fit", "hot lead")):
        points += 10
        reasons.append("✅ Your sheet marks this lead as a good fit.")
    if any(w in notes for w in ("too big", "too small", "not a fit", "bad fit", "closed")):
        points -= 30
        reasons.append("⛔ Your sheet marks this lead as not a fit.")

    if points >= 45:
        label = IMPORTANT
    elif points >= 20:
        label = MAYBE
    else:
        label = NOT_IMPORTANT
    if cap == MAYBE and label == IMPORTANT:
        label = MAYBE
    return label, points, reasons


def add_priority(df):
    """Returns a copy of df with priority, priority_points and why columns."""
    out = df.copy()
    counts = domain_counts(df)
    res = [lead_priority(r, counts) for r in df.to_dict("records")]
    out["priority"] = [r[0] for r in res]
    out["priority_points"] = [r[1] for r in res]
    out["why"] = [" ".join(r[2]) for r in res]
    out["why_list"] = [r[2] for r in res]
    return out
