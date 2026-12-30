"""
Website audit: visits a lead's website and lists real, checkable problems.

Every finding is something we actually observed, so the email never
claims a problem that isn't there.
"""
import re
import socket
import time
import datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
}
TIMEOUT = 15


NO_SITE_WORDS = {"", "-", "--", "n/a", "na", "none", "null", "no", "no website", "nil", "tbd", "?"}


def normalize_url(url: str) -> str:
    """Cleans a website cell. Returns '' when the cell doesn't hold a real address."""
    url = (url or "").strip()
    if url.lower() in NO_SITE_WORDS:
        return ""
    url = re.split(r"[,;\s]+", url)[0].strip()      # "site.com, other.com" -> first one
    if "@" in url or "." not in url:                # an email address or a bare word isn't a site
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _issue(severity, title, detail):
    # severity: "critical", "high", "medium", "low"
    return {"severity": severity, "title": title, "detail": detail}


def _fetch(url):
    """Try the URL; if HTTPS fails, fall back to HTTP.

    Returns (response, error, https_problem) where https_problem is None (HTTPS fine),
    "ssl" (certificate broken), "none" (site has no HTTPS at all) or "unclear" (timeout etc.).
    """
    try:
        start = time.time()
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        r.elapsed_total = time.time() - start
        return r, None, None
    except requests.RequestException as e:
        # HTTPS failed. Try plain HTTP before concluding the site is down, so we never
        # wrongly tell a client their site is down.
        https_error = str(e)
        if not url.startswith("https://"):
            return None, https_error, None
        if isinstance(e, requests.exceptions.SSLError):
            problem = "ssl"
        elif isinstance(e, requests.exceptions.Timeout):
            problem = "unclear"        # could be our network, so we won't claim anything about SSL
        else:
            problem = "none"           # connection refused on port 443 etc.
        http_url = url.replace("https://", "http://", 1)
        try:
            start = time.time()
            r = requests.get(http_url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
            r.elapsed_total = time.time() - start
            if r.url.startswith("https://"):   # HTTP redirected us to a working HTTPS site after all
                return r, None, "unclear"
            return r, https_error, problem
        except requests.RequestException as e2:
            return None, f"{https_error} / HTTP also failed: {e2}", None


def _round_trip(url: str) -> float | None:
    """Fastest of 3 network round trips to the site's server, in seconds."""
    p = urlparse(url)
    host, port = p.hostname, p.port or (443 if p.scheme == "https" else 80)
    if not host:
        return None
    best = None
    for _ in range(3):
        try:
            t = time.time()
            socket.create_connection((host, port), timeout=5).close()
            d = time.time() - t
            best = d if best is None else min(best, d)
        except OSError:
            pass
    return best


def audit_website(url: str) -> dict:
    """Returns {"url", "reachable", "load_seconds", "issues": [...], "positives": [...]}"""
    url = normalize_url(url)
    result = {"url": url, "reachable": False, "load_seconds": None,
              "issues": [], "positives": []}
    if not url:
        result["issues"].append(_issue("critical", "No website listed",
                                       "The business has no website address on file."))
        return result

    r, err, https_problem = _fetch(url)
    issues, positives = result["issues"], result["positives"]
    if r is None:  # one more try after a pause: a short network hiccup is not a dead website
        time.sleep(4)
        r, err, https_problem = _fetch(url)

    if r is None:
        issues.append(_issue("critical", "Website is down or unreachable",
                             f"The site could not be loaded at all ({err[:150]})."))
        return result

    result["reachable"] = True
    result["final_url"] = r.url
    result["load_seconds"] = round(r.elapsed_total, 1)
    content_type = r.headers.get("Content-Type", "")
    html_lower = r.text.lower() if "html" in content_type.lower() else ""

    # ---------- Bot protection ----------
    # Many sites (Cloudflare etc.) block automated checkers with 401/403/429, or show a
    # "Just a moment..." challenge page. The site is probably fine for humans, so report
    # nothing rather than make a false claim.
    challenge = any(m in html_lower for m in ("cf-chl", "challenge-platform", "just a moment...",
                                               "enable javascript and cookies to continue",
                                               "checking your browser", "access denied"))
    if r.status_code in (401, 403, 429) or challenge or (
            r.status_code == 503 and "cloudflare" in r.headers.get("Server", "").lower()):
        result["blocked"] = True
        positives.append("Site blocks automated checks, so it could not be fully analysed")
        return result

    # ---------- Availability ----------
    # Stop here on an error page: its HTML is not the real site, so analysing it further
    # would invent problems (no title, no contact form...) that may not exist.
    if r.status_code >= 500:
        issues.append(_issue("critical", f"Server error ({r.status_code})",
                             "Visitors see an error page instead of the website."))
        return result
    if r.status_code >= 400:
        issues.append(_issue("critical", f"Page error ({r.status_code})",
                             "The homepage returns an error instead of content."))
        return result

    # ---------- Security ----------
    if https_problem == "ssl":
        issues.append(_issue("high", "Broken or missing SSL certificate",
                             "Browsers show a 'Not Secure' warning, which scares visitors away "
                             "and hurts Google ranking."))
    elif https_problem == "none" or (https_problem is None and not r.url.startswith("https://")):
        issues.append(_issue("high", "Site not using HTTPS",
                             "The site loads over insecure HTTP; Chrome marks it 'Not Secure'."))
    elif https_problem == "unclear":
        positives.append("HTTPS not judged (connection was unclear from here)")
    else:
        positives.append("Uses HTTPS")

    # ---------- Speed ----------
    # We may check from another continent, far from most US servers. Each round trip across the world adds
    # delay a US visitor never sees, so subtract it to estimate the time for a local visitor.
    secs = result["load_seconds"]
    if secs is not None:
        rtt = _round_trip(r.url)
        hops = 1 + len(r.history)                      # each redirect repeats the handshakes
        per_hop = 4 if r.url.startswith("https://") else 2
        est = max(0.1, secs - (rtt or 0) * per_hop * hops)
        result["round_trip_seconds"] = rtt
        result["est_local_seconds"] = round(est, 1)
        if rtt is None:
            positives.append("Speed not judged (couldn't measure network distance)")
        elif est > 6:
            issues.append(_issue("high", "Very slow loading",
                                 f"Estimated about {est:.1f}s to load for a US visitor. Over half of "
                                 "mobile visitors leave if a page takes more than 3 seconds."))
        elif est > 3.5:
            issues.append(_issue("medium", "Slow loading",
                                 f"Estimated about {est:.1f}s to load for a US visitor (goal: under 3s)."))
        else:
            positives.append(f"Loads reasonably fast (about {est:.1f}s for a US visitor)")

    size_kb = len(r.content) / 1024
    if size_kb > 3000:
        issues.append(_issue("medium", "Heavy page",
                             f"The homepage HTML alone is {size_kb:,.0f} KB, which slows phones."))

    if not html_lower:
        return result  # not a web page (a PDF, an image...), so nothing more to check

    soup = BeautifulSoup(r.text, "html.parser")

    # ---------- Mobile ----------
    if not soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)}):
        issues.append(_issue("high", "Not mobile-friendly",
                             "The site is missing mobile settings, so it likely looks tiny or "
                             "broken on phones, where most visitors browse."))
    else:
        positives.append("Has mobile viewport setting")

    # ---------- SEO basics ----------
    title = soup.title.get_text(strip=True) if soup.title else ""
    if not title:
        issues.append(_issue("high", "Missing page title",
                             "No page title, so Google has little to show in search results."))
    elif len(title) < 10:
        issues.append(_issue("medium", "Weak page title",
                             f"The page title is just \"{title}\", which doesn't help search ranking."))

    desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if not desc or not (desc.get("content") or "").strip():
        issues.append(_issue("medium", "Missing meta description",
                             "No search description, so Google picks random text to show."))

    h1s = soup.find_all("h1")
    if len(h1s) == 0:
        issues.append(_issue("low", "No main heading (H1)",
                             "There's no main headline, which weakens SEO and clarity."))

    imgs = soup.find_all("img")
    no_alt = [i for i in imgs if not (i.get("alt") or "").strip()]
    if imgs and len(no_alt) >= 3:
        issues.append(_issue("low", "Images missing descriptions",
                             f"{len(no_alt)} of {len(imgs)} images have no alt text "
                             "(hurts SEO and accessibility)."))

    # BeautifulSoup checks each rel value separately, e.g. "icon" or "apple-touch-icon"
    has_icon_tag = bool(soup.find("link", rel=lambda v: bool(v) and "icon" in str(v).lower()))
    has_default_icon = False
    if not has_icon_tag:  # browsers also look for /favicon.ico automatically
        try:
            fi = requests.get(urljoin(r.url, "/favicon.ico"), headers=HEADERS, timeout=8)
            has_default_icon = fi.status_code == 200 and len(fi.content) > 0 and \
                "html" not in fi.headers.get("Content-Type", "").lower()
        except requests.RequestException:
            has_default_icon = True  # couldn't tell, so don't claim it's missing
    if not (has_icon_tag or has_default_icon):
        issues.append(_issue("low", "No favicon",
                             "There's no browser-tab icon, which makes the site look unfinished."))

    # ---------- Outdated signals ----------
    year_now = datetime.date.today().year
    # A year followed by a dash ("© 2015 - ...") is the start of a range, and many sites fill the
    # current year with JavaScript, so neither can be called outdated.
    js_year = "getfullyear" in html_lower
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})(?!\s*[-–])",
                                        html_lower)]
    if years and not js_year:
        latest = max(years)
        if latest <= year_now - 2:
            issues.append(_issue("medium", "Outdated copyright year",
                                 f"The footer still says {latest}, which makes the business "
                                 "look inactive."))

    flash_tags = [t for t in soup.find_all(["object", "embed"])
                  if "shockwave-flash" in str(t.get("type", "")).lower()
                  or str(t.get("src", "") or t.get("data", "")).lower().split("?")[0].endswith(".swf")]
    if flash_tags:  # real embedded Flash content, not just a mention of ".swf" somewhere in the code
        issues.append(_issue("high", "Uses Flash",
                             "Parts of the site use Flash, which no modern browser can show."))

    jq = re.search(r"jquery[.-]?(1\.\d+(\.\d+)?)", html_lower)
    if jq:
        issues.append(_issue("medium", "Outdated code libraries",
                             f"The site runs jQuery {jq.group(1)} from over a decade ago, "
                             "a known security risk."))

    gen = soup.find("meta", attrs={"name": re.compile("^generator$", re.I)})
    if gen and gen.get("content"):
        g = gen["content"]
        m = re.search(r"wordpress\s*(\d+)\.(\d+)", g, re.I)
        if m and int(m.group(1)) < 6:
            issues.append(_issue("high", "Outdated WordPress",
                                 f"Running {g}, which no longer gets security updates."))

    # ---------- Conversion ----------
    # Look at link/button TEXT (including nested <span>s), link addresses, forms, email/phone
    # inputs and booking widgets, so a real "Contact" button is never missed.
    contact_words = re.compile(r"contact|quote|estimate|book|schedule|appointment|consult|get started|"
                               r"request|inquir|enquir|free assessment|get in touch|reach us", re.I)
    has_form = bool(soup.find("form")) or bool(soup.find("input", attrs={"type": re.compile("email|tel", re.I)}))
    clickable = soup.find_all(["a", "button"])
    has_contact_text = any(contact_words.search(t.get_text(" ", strip=True)) for t in clickable)
    has_contact_href = any(contact_words.search(str(t.get("href", ""))) for t in clickable)
    booking_tools = ("calendly", "acuityscheduling", "housecallpro", "servicetitan", "jobber", "zocdoc",
                     "nexhealth", "localmed", "vagaro", "mindbody", "square.site", "squareup.com/appointments",
                     "setmore", "booksy", "schedulicity", "hubspot.com/meetings")
    has_booking = any(b in html_lower for b in booking_tools)
    if not (has_form or has_contact_text or has_contact_href or has_booking):
        issues.append(_issue("high", "No easy way to contact or request a quote",
                             "There's no contact form or clear 'Contact / Get a Quote' button "
                             "on the homepage, so interested visitors leave."))
    has_tel = bool(soup.find("a", href=re.compile(r"^tel:", re.I)))
    if not has_tel:
        issues.append(_issue("low", "Phone number not tap-to-call",
                             "Mobile visitors can't tap to call the business."))

    chat_markers = ["intercom", "drift", "tawk.to", "livechat", "zendesk", "crisp.chat", "tidio", "hubspot",
                    "chatbot", "gorgias", "olark", "podium", "birdeye", "nextiva", "smith.ai", "chatra",
                    "freshchat", "freshdesk", "liveperson", "botpress", "manychat", "landbot", "kommunicate",
                    "jivochat", "jivosite", "purechat", "chaport", "respond.io", "snapengage", "comm100",
                    "userlike", "conversational", "chat-widget", "chatwidget", "webchat", "web-chat",
                    "chat_widget", "leadconnector", "gohighlevel", "ghl", "textrequest", "text-request",
                    "signpost", "thryv", "emitrr", "weave.com", "getweave", "solutionreach", "chatstat"]
    script_chat = any("chat" in (s.get("src") or "").lower() for s in soup.find_all("script", src=True))
    if not (script_chat or any(m in html_lower for m in chat_markers)):
        issues.append(_issue("low", "No live chat or AI assistant",
                             "Visitors can't get instant answers after hours; an AI assistant "
                             "could capture those leads."))

    # ---------- Broken links (sample) ----------
    base_host = urlparse(r.url).netloc
    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(r.url, a["href"])
        p = urlparse(href)
        if p.scheme in ("http", "https") and p.netloc == base_host and href not in links:
            links.append(href.split("#")[0])
    broken = []
    for link in links[:8]:
        try:
            lr = requests.head(link, headers=HEADERS, timeout=8, allow_redirects=True)
            if lr.status_code >= 400:  # some servers reject HEAD; confirm with a real GET
                lr = requests.get(link, headers=HEADERS, timeout=8)
            if lr.status_code in (404, 410):  # only count truly missing pages as broken
                broken.append(link)
        except requests.RequestException:
            pass  # a timeout isn't proof the link is broken
    if broken:
        issues.append(_issue("medium", "Broken links",
                             f"{len(broken)} of the first {min(8, len(links))} internal links "
                             f"we checked are broken (e.g. {broken[0]})."))

    return result


SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SEVERITY_POINTS = {"critical": 40, "high": 20, "medium": 10, "low": 3}


def need_score(audit: dict) -> int:
    """0-100: how much this business needs our help. Higher = better prospect."""
    issues = audit.get("issues", [])
    pts = sum(SEVERITY_POINTS.get(i["severity"], 0) for i in issues if i["severity"] != "low")
    pts += min(9, sum(SEVERITY_POINTS["low"] for i in issues if i["severity"] == "low"))
    return min(100, pts)  # small cosmetic issues alone can't make a lead "Hot"


def need_label(score: int) -> str:
    if score >= 40:
        return "🔥 Hot"
    if score >= 20:
        return "🌤️ Warm"
    return "❄️ Cold"


def summarize(audit: dict, max_items: int = 6) -> str:
    """Short human-readable list, most serious first."""
    issues = sorted(audit.get("issues", []), key=lambda i: SEVERITY_ORDER.get(i["severity"], 9))
    if audit.get("blocked"):
        return "Could not check (site blocks automated visitors), so review it manually"
    if not issues:
        return "No major issues found"
    return "; ".join(f"[{i['severity'].upper()}] {i['title']}" for i in issues[:max_items])


if __name__ == "__main__":
    import json, sys
    print(json.dumps(audit_website(sys.argv[1] if len(sys.argv) > 1 else "example.com"), indent=2))
