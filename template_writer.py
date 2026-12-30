"""
Free "no-AI" email writer: fills a professional template with the lead's name
and the real problems the website check found. No API key needed.
"""
import hashlib

from email_writer import Email
from issue_ranker import rank_issues, fixes_sentence
from priority import domain_of

# Issue title (start of it) -> plain-English sentence about what it costs the business
PHRASES = {
    "Website is down": "your website isn't loading right now, so anyone searching for you online hits a dead end",
    "No website listed": "we couldn't find a website for your business, which means customers searching online find your competitors instead",
    "Server error": "your homepage is showing a server error instead of your site",
    "Page error": "your homepage is returning an error page to visitors",
    "Broken or missing SSL": "browsers show a \"Not Secure\" warning on your site, which makes many visitors leave immediately",
    "Site not using HTTPS": "your site loads without HTTPS, so Chrome labels it \"Not Secure\" and Google ranks it lower",
    "Very slow loading": "your homepage takes a long time to load, and most mobile visitors give up after about 3 seconds",
    "Slow loading": "your homepage loads slower than Google recommends, which costs you visitors and search ranking",
    "Heavy page": "your homepage is very heavy, which makes it slow on phones",
    "Not mobile-friendly": "the site isn't set up for phones, where most of your customers are browsing",
    "Missing page title": "your homepage has no page title, so Google has little to show people in search results",
    "Weak page title": "your page title is very short, which makes it harder for customers to find you on Google",
    "Missing meta description": "there's no search description, so Google shows random text from your page instead of your best pitch",
    "Outdated copyright year": "the footer shows an old year, which can make the business look inactive",
    "Uses Flash": "parts of the site rely on Flash, which modern browsers can't display at all",
    "Outdated code libraries": "the site runs on old code libraries with known security risks",
    "Outdated WordPress": "the site runs an old version of WordPress that no longer gets security updates",
    "No easy way to contact": "there's no clear contact form or \"Get a Quote\" button on the homepage, so interested visitors leave without reaching you",
    "Broken links": "some links on the site are broken, which frustrates visitors and hurts your Google ranking",
    "No main heading": "the homepage has no main headline, which weakens your Google ranking",
    "Images missing descriptions": "many images are missing descriptions, which hurts SEO and accessibility",
    "Phone number not tap-to-call": "mobile visitors can't tap your phone number to call you",
    "No live chat": "visitors can't get instant answers after hours, so those leads go cold",
    "No favicon": "the site has no browser-tab icon, a small detail that makes it look unfinished",
}

OPENERS = [
    "I came across {company} while looking at {kind} businesses and took a quick look at your website.",
    "I was checking out {poss} website this week and wanted to give you a heads-up.",
    "I ran a quick free check on {poss} website and wanted to share what I found.",
]
# Subjects: short, specific to THIS business, and curious enough to open.
# They read like a note from a real person, not an ad: no "FREE", no "!", no ALL CAPS,
# which also keeps them out of spam folders.
SUBJECTS_PROBLEM = [
    "Quick question about {poss} website",
    "Noticed something on {poss} site",
    "Found a few issues on {poss} site",
]
SUBJECTS_LIGHT = [
    "{company}: missed calls after hours?",
    "Who answers {poss} calls at night?",
    "{company} + an AI assistant?",
]


def _pick(options, seed):
    h = int(hashlib.md5(seed.encode()).hexdigest(), 16)
    return options[h % len(options)]


def _phrase(title):
    for key, text in PHRASES.items():
        if title.startswith(key):
            return text
    return title[0].lower() + title[1:]


TITLES = {"dr", "mr", "mrs", "ms", "miss", "prof"}
BUSINESS_WORDS = {"roofing", "roof", "llc", "inc", "co", "company", "dental", "dentistry", "spa", "medspa",
                  "solar", "hvac", "air", "heating", "cooling", "team", "office", "info", "sales",
                  "services", "service", "group", "clinic", "care", "the", "and", "&", "of"}


def first_name(contact: str, company: str = "") -> str:
    """The contact's first name if it really looks like a person's name, otherwise ''."""
    contact = (contact or "").strip()
    words = contact.replace(",", " ").split()
    if not words or len(words) > 4:
        return ""
    if contact.lower() == (company or "").strip().lower():
        return ""
    for w in words:
        clean = w.strip(".'’-")
        if not clean.replace("-", "").replace("'", "").isalpha():
            return ""                       # digits, symbols, emails etc.
        if clean.lower() in BUSINESS_WORDS or clean.lower().endswith(("'s", "’s")):
            return ""                       # "charlotte pro roofing's" is a business, not a person
    first = words[0].strip(".'’")
    if first.lower() in TITLES:                 # "Dr. Smith" -> "Dr. Smith", never "Dr"
        if len(words) < 2:
            return ""
        last = words[-1].strip(".'’")
        return f"{first[0].upper()}{first[1:].lower()}. {last[0].upper()}{last[1:]}"
    if len(first) < 2:
        return ""
    return first[0].upper() + first[1:]


# ---------- Email styles: each website gets the shape that fits it best ----------
URGENT_KEYS = {"down", "nosite", "error", "ssl", "flash"}

SCENES = {  # a short picture of THEIR customer, used by the "story" style
    "home_services": "Picture a homeowner with an urgent problem at 9 PM, searching on their phone "
                     "and landing on {poss} website.",
    "health": "Imagine a new patient looking for a {kind} on their phone tonight and landing on {poss} website.",
    "solar": "Homeowners thinking about solar usually compare several companies online before they call anyone, "
             "and {poss} website is one they'll see.",
    "professional": "Most people check a {kind}'s website before they ever pick up the phone.",
    "local_retail": "Picture a customer nearby looking you up on their phone before deciding where to go.",
}

SUBJECT_BY_KEY = {  # the subject names the main problem, so the owner knows why to open it
    "down": ["{poss} website won't load for me", "Tried to visit {poss} site today"],
    "nosite": ["Couldn't find {poss} website", "Looked for {company} online"],
    "error": ["Saw an error on {poss} site", "{poss} website is showing an error"],
    "ssl": ["Chrome warns visitors about {poss} site", "{poss} site says \"Not Secure\""],
    "mobile": ["Tried {poss} site on my phone", "{poss} site on mobile"],
    "contact": ["How do customers reach {company} online?", "Visitors leaving {poss} site without calling?"],
    "tel": ["Couldn't tap to call {company}", "Calling {company} from a phone"],
    "speed": ["{poss} site took a while to load", "Is {poss} site losing visitors?"],
    "chat": ["Who answers {poss} website at 9pm?", "Missed leads after hours at {company}?"],
    "title": ["Searched for {company} on Google"],
    "meta": ["Searched for {company} on Google", "What Google shows for {company}"],
    "copyright": ["Quick question about {poss} website"],
    "broken": ["Found broken links on {poss} site"],
    "oldcode": ["Something outdated on {poss} site"],
    "flash": ["Parts of {poss} site aren't showing"],
}
SUBJECT_BY_KEY_HEALTH = {"contact": ["Can patients book with {company} online?", "Online booking for {company}?"]}


def _short_name(company: str) -> str:
    """'Sunstate Mechanical Contractors, Inc.' -> 'Sunstate Mechanical Contractors' (subjects only)."""
    import re
    n = re.split(r"\s[-|–—:]\s|,\s(?:a|an|the)\s", company.strip(), maxsplit=1)[0]  # drop "- Solar Panel Repair..."
    n = re.sub(r"[,\s]+(llc|l\.l\.c\.|inc\.?|incorporated|co\.|corp\.?|ltd\.?|pllc|pc)$", "",
               n.strip(), flags=re.I)
    return n.strip(" ,") or company


CTAS = [
    "Would you be open to a free 15-minute call this week? I'll walk you through what I found, no obligation.",
    "Want me to send over a short, free list of the exact fixes? Just reply \"yes\".",
    "Worth a quick 15-minute chat this week? Happy to show you what I found, no strings attached.",
]

CTAS_AI = [
    "Would a quick 15-minute call to see how this could work for {company} be useful?",
    "Open to a short call this week? I can show you a quick example, no obligation.",
]

URGENT_FOLLOW = {
    "down": "Most people who hit a dead end simply call the next company on Google.",
    "nosite": "Customers searching online are finding your competitors instead.",
    "error": "Visitors see an error instead of your business, and most won't come back.",
    "ssl": "Google also ranks \"Not Secure\" sites lower, so fewer people find you in the first place.",
    "flash": "Those sections show up blank or broken for visitors, which makes the whole site look outdated.",
}


def _cap(t: str) -> str:
    return t[0].upper() + t[1:] if t else t


def _why(i: dict) -> str:
    return i["why_for_them"] or _phrase(i["title"])


def _compliment(audit: dict) -> str:
    """A genuine compliment, built ONLY from things the check confirmed are good."""
    pos = " ".join(audit.get("positives", [])).lower()
    good = []
    if "uses https" in pos:
        good.append("it's secure")
    if "loads reasonably fast" in pos or "loads quickly" in pos:
        good.append("it loads quickly")
    if "mobile viewport" in pos:
        good.append("it works on phones")
    if not good:
        return ""
    return good[0] if len(good) == 1 else ", ".join(good[:-1]) + " and " + good[-1]


def choose_style(lead: dict, audit: dict) -> str:
    """Which email shape fits this website best."""
    r = rank_issues(lead, audit)
    serious = [i for i in r["issues"] if i["impact"] >= 25]
    if not serious:
        return "ai_idea"
    if serious[0]["key"] in URGENT_KEYS:
        return "urgent"
    if len(serious) == 1:
        return "compliment" if _compliment(audit) else "quick_wins"
    if r["industry"] in SCENES:
        # alternate story / list between businesses so emails don't all look alike
        return _pick(["story", "quick_wins"], (lead.get("email") or lead.get("company", "")).lower())
    return "quick_wins"


# ---------- One line about what AI could do for THEIR business, beyond the website ----------
# (no promised numbers or results, only what we'd build)
BIG_IDEAS = {
    "home_services": ["build AI tools that follow up on every estimate automatically, so no job slips through the cracks",
                      "set up AI that answers calls and messages after hours and books jobs into your calendar",
                      "automate scheduling, reminders and review requests, so your team spends less time on admin"],
    "health": ["set up AI that sends appointment reminders and answers patient questions 24/7",
               "automate patient intake and follow-ups, so your front desk spends less time on the phone",
               "build AI tools that bring back patients who are due for their next visit"],
    "solar": ["build AI that qualifies homeowners and follows up on every quote automatically",
              "automate proposals and follow-ups, so your sales team spends time only on serious buyers",
              "set up AI that answers savings and financing questions 24/7 and books consultations"],
    "professional": ["automate client intake and document collection, so your team spends less time on paperwork",
                     "build AI tools that qualify prospects and follow up with them automatically",
                     "build custom software around how your firm already works"],
    "local_retail": ["set up AI that answers customer questions and takes bookings 24/7",
                     "automate reminders, reviews and repeat-customer offers"],
    "general": ["build AI automation that handles follow-ups and lead qualification, so your team saves time",
                "build custom software around the way your business already works",
                "set up AI that answers customer questions and captures leads 24/7"],
}


# ---------- "How we can help" section: same services, tailored to each client ----------
HELP_HEADINGS = [
    "Here's how we can help:",
    "Beyond these fixes, here's how we can help {company}:",
    "A few other ways we could help {company} grow:",
]
HELP_EXAMPLES = {  # a short example per service type, in the client's own world
    "home_services": {"web": "built to turn visitors into estimate requests",
                      "ai": "like answering homeowners and booking jobs after hours",
                      "soft": "like scheduling, quotes and job tracking"},
    "health": {"web": "built to turn visitors into booked patients",
               "ai": "like appointment reminders and answering patient questions",
               "soft": "like patient intake and follow-up"},
    "solar": {"web": "built to turn homeowners' research into quote requests",
              "ai": "like qualifying homeowners and following up on quotes",
              "soft": "like proposals and pipeline tracking"},
    "professional": {"web": "built to turn visitors into consultation requests",
                     "ai": "like client intake and follow-up with prospects",
                     "soft": "like client onboarding and document workflows"},
    "local_retail": {"web": "built to bring more customers through your door",
                     "ai": "like answering customer questions and taking bookings 24/7",
                     "soft": "like bookings and loyalty programs"},
    "general": {"ai": "like answering customer questions 24/7"},
}
WEB_KEYS = {"down", "nosite", "error", "ssl", "speed", "heavy", "mobile", "title", "meta", "h1", "alt",
            "favicon", "copyright", "flash", "oldcode", "contact", "tel", "broken"}


def _service_type(label: str) -> str:
    l = label.lower()
    if any(w in l for w in ("ai", "automation", "agent", "chatbot")):
        return "ai"
    if any(w in l for w in ("website", "web ", "site", "seo")):
        return "web"
    if any(w in l for w in ("software", "app", "custom")):
        return "soft"
    return "other"


def personalize_help(block: str, company: str, industry: str, keys: set, style: str, seed: str) -> str:
    """Keeps your services and wording, but orders them by relevance to THIS client,
    adds a short example from their kind of business, and varies the heading."""
    block = (block or "").strip()
    if not block:
        return ""
    lines = [l.rstrip() for l in block.splitlines() if l.strip()]
    bullets = [l for l in lines if l.lstrip().startswith(("-", "•", "*"))]
    others = [l for l in lines if l not in bullets]
    if not bullets:
        return block.replace("{company}", company)

    wants_web = bool(keys & WEB_KEYS) and style != "ai_idea"
    wants_ai = style == "ai_idea" or "chat" in keys or industry in ("health", "home_services")

    def score(b):
        t = _service_type(b.split(":", 1)[0])
        return -(2 if (t == "web" and wants_web) or (t == "ai" and wants_ai and not wants_web) else
                 1 if (t == "ai" and wants_ai) else 0)

    # Your bullets, most relevant first. (No extra examples: the "Beyond the website..." line
    # already gives one tailored example, and repeating it made emails long.)
    tailored = ["- " + b.lstrip("-•* ").rstrip(". ") for b in sorted(bullets, key=score)]

    heading = others[0] if others else "Here's how we can help:"
    if heading.strip().lower().rstrip(":") in ("here's how we can help", "here’s how we can help", "how we can help"):
        options = [h for h in HELP_HEADINGS if style != "ai_idea" or "fixes" not in h]  # no fixes in that email
        heading = _pick(options, seed + "help").format(company=company)
    rest = others[1:] if others else []
    return "\n".join([heading.replace("{company}", company)] + tailored + rest)


STYLE_LABELS = {"urgent": "⚠️ Urgent heads-up", "story": "📖 Customer story", "quick_wins": "✅ Quick wins",
                "compliment": "👍 Compliment + one fix", "ai_idea": "🤖 AI assistant idea"}


def write_email_template(lead: dict, audit: dict, profile: dict) -> Email:
    company = (lead.get("company") or "").strip() or domain_of(lead.get("website", "")) or "your business"
    poss = company + ("'" if company.endswith("s") else "'s")  # "Guys' website", "Acme's website"
    first = first_name(lead.get("contact_name", ""), company)
    greeting = f"Hi {first}," if first else "Hi there,"
    seed = (lead.get("email") or company).lower()
    us = profile.get("company_name", "Acme Agency")
    line = (profile.get("intro_line") or "").strip().rstrip(".")
    intro = f" ({line[0].lower() + line[1:]})" if line else ""  # e.g. "At Acme Agency (founded by ...),"

    # Problems ordered by how much they matter for THIS kind of business (see issue_ranker.py)
    r = rank_issues(lead, audit)
    serious = [i for i in r["issues"] if i["impact"] >= 25]   # worth mentioning to a busy owner
    top = serious[:2]   # the website is the opener, not the whole pitch
    style = choose_style(lead, audit)
    fmt = {"company": company, "poss": poss, "kind": r["kind"]}
    short = _short_name(company)  # subjects drop "LLC", "Inc." so they read naturally
    sfmt = {**fmt, "company": short, "poss": short + ("'" if short.endswith("s") else "'s")}
    # The bigger picture: Acme Agency is an AI partner, not just a website fixer
    big = "Beyond the website, we " + _pick(BIG_IDEAS.get(r["industry"], BIG_IDEAS["general"]), seed + "big") + "."

    if style != "ai_idea":
        key = top[0]["key"]
        options = (SUBJECT_BY_KEY_HEALTH.get(key) if r["industry"] == "health" else None) or \
            SUBJECT_BY_KEY.get(key) or SUBJECTS_PROBLEM
        subject = _pick(options, seed).format(**sfmt)
    else:
        subject = _pick(SUBJECTS_LIGHT, seed).format(**sfmt)

    if style == "urgent":
        main = top[0]
        others = [i for i in top[1:] if i["key"] != main["key"]][:1]
        middle = (f"Quick heads-up: {_why(main)}.\n\n"
                  f"{URGENT_FOLLOW.get(main['key'], 'That quietly costs you customers every day.')}"
                  + (f" I also noticed that {_why(others[0])}." if others else "")
                  + f"\n\nThe good news: this is usually a quick fix. At {us}{intro}, "
                    f"we'd {fixes_sentence([main] + others, r['industry'])}. {big}")
    elif style == "story":
        bullets = "\n".join(f"- {_cap(_why(i))}" for i in top)
        middle = (f"{SCENES[r['industry']].format(**fmt)} Right now, a couple of things could send them "
                  f"to someone else:\n\n{bullets}\n\n"
                  f"Both are quick fixes: at {us}{intro}, we'd {fixes_sentence(top, r['industry'])}. {big}")
    elif style == "compliment":
        main = top[0]
        middle = (f"I was looking at how {company} wins new customers online, and your website does a lot "
                  f"right: {_compliment(audit)}. One small thing stood out: {_why(main)}.\n\n"
                  f"That's an easy fix. At {us}{intro}, we'd {fixes_sentence([main], r['industry'])}. {big}")
    elif style == "quick_wins":
        n = len(top)
        word = {1: "one quick win", 2: "two quick wins", 3: "three quick wins"}[n]
        bullets = "\n".join(f"- {_cap(_why(i))}" for i in top)
        middle = (f"I was looking at how {company} brings in new customers and spotted {word}:\n\n"
                  f"{bullets}\n\n"
                  f"At {us}{intro}, we'd {fixes_sentence(top, r['industry'])}. {big}")
    else:  # ai_idea
        no_chat = any(i["key"] == "chat" for i in r["issues"])
        hook = (f"I noticed visitors on {poss} website can't get answers after hours, and had an idea that might help. "
                if no_chat else f"I came across {company} and had an idea that might help. ")
        middle = (hook + f"Many businesses like yours now use an AI assistant that answers questions and "
                  f"books appointments 24/7, so no lead slips through, even at night.\n\n"
                  f"At {us}{intro}, we build tailored AI assistants and agentic workflows that plug "
                  f"into the tools you already use.")

    ctas = CTAS_AI if style == "ai_idea" else CTAS  # a closing question that fits the email
    proof = (profile.get("proof_line") or "").strip()   # e.g. "We work with clients across the US in ..."
    if proof:
        middle += " " + (proof if proof.endswith((".", "!")) else proof + ".")
    help_block = personalize_help(profile.get("help_block", ""), company, r["industry"],
                                  {i["key"] for i in r["issues"]}, style, seed)
    if help_block:
        middle += "\n\n" + help_block
    body = f"{greeting}\n\n{middle}\n\n{_pick(ctas, seed + style).format(**fmt)}\n\n{profile.get('signature', '')}"
    return Email(subject=subject, body=body)
