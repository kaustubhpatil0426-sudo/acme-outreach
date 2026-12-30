"""
Puts each website's problems in the order that matters most for THAT business.

A roofer loses the most when homeowners can't tap to call; a dentist loses the most when
patients can't book online. So we detect the type of business, then rank every problem by
(how serious it is) x (how much it matters for this kind of business), and explain each one
in words that fit the business.
"""
import re

# ---------- 1. What kind of business is it? ----------
INDUSTRIES = {  # checked in this order; the first matching word wins
    "home_services": ("home services company",
                      ["roof", "hvac", "heating", "cooling", "air condition", "ac", "plumb", "electric",
                       "gutter", "pest", "garage door", "remodel", "contractor", "mechanical", "restoration",
                       "construction", "handyman", "tempera", "lawn", "landscap", "painting", "cleaning",
                       "fenc", "paving", "concrete", "siding", "insulation", "tree service", "locksmith"]),
    "health": ("clinic", ["dental", "dentist", "dentistry", "orthodont", "medspa", "med spa", "spa",
                          "aesthetic", "skin", "derma", "botox", "laser", "chiropract", "wellness",
                          "clinic", "medical"]),
    "solar": ("solar company", ["solar", "sunpower", "energy", "sun service"]),
    "professional": ("firm", ["law", "lawyer", "attorney", "legal", "account", "cpa", "tax", "insurance",
                              "financial", "consult"]),
    "local_retail": ("business", ["restaurant", "cafe", "salon", "barber", "bakery", "fitness", "gym",
                                  "studio", "boutique"]),
}
NICE_NAMES = {  # how we call the business in sentences
    "roof": "roofing company", "hvac": "HVAC company", "heating": "HVAC company", "cooling": "HVAC company",
    "air condition": "HVAC company", "ac": "HVAC company", "tempera": "HVAC company",
    "mechanical": "HVAC company", "plumb": "plumbing company", "electric": "electrical company",
    "gutter": "gutter company", "pest": "pest control company", "garage door": "garage door company",
    "remodel": "remodeling company", "restoration": "restoration company", "construction": "construction company",
    "contractor": "contractor", "lawn": "lawn care company", "landscap": "landscaping company",
    "painting": "painting company", "cleaning": "cleaning company", "fenc": "fencing company",
    "paving": "paving company", "concrete": "concrete company", "locksmith": "locksmith",
    "dental": "dental practice", "dentist": "dental practice", "dentistry": "dental practice",
    "orthodont": "orthodontic practice", "medspa": "med spa", "med spa": "med spa", "spa": "med spa",
    "aesthetic": "med spa", "botox": "med spa", "laser": "med spa", "skin": "skin clinic", "derma": "skin clinic",
    "medical": "medical practice", "chiropract": "chiropractic practice", "wellness": "wellness center",
    "solar": "solar company", "energy": "energy company", "law": "law firm", "lawyer": "law firm",
    "attorney": "law firm", "legal": "law firm", "account": "accounting firm", "cpa": "accounting firm",
    "tax": "tax firm", "insurance": "insurance agency", "financial": "financial advisory firm",
    "consult": "consulting firm", "restaurant": "restaurant", "cafe": "cafe", "salon": "salon",
    "barber": "barbershop", "bakery": "bakery", "fitness": "fitness studio", "gym": "gym",
}


def _matches(word: str, text: str, domain: str) -> bool:
    """Word match that doesn't confuse 'lawn' with 'law' or 'space' with 'spa'."""
    w = word.strip()
    pat = rf"\b{re.escape(w)}\b" if len(w) <= 3 else rf"\b{re.escape(w)}"
    if re.search(pat, text):
        return True
    return len(w) >= 4 and w in domain   # "hsroofing.com" has no word boundary before "roofing"


def detect_industry(lead: dict) -> tuple[str, str]:
    """Returns (industry key, a friendly name like 'roofing company')."""
    text = " ".join(str(lead.get(k, "")) for k in ("company", "notes")).lower()
    text = re.sub(r"[^a-z ]", " ", text)
    domain = re.sub(r"^https?://(www\.)?", "", str(lead.get("website", "")).lower()).split("/")[0]
    for key, (default_name, words) in INDUSTRIES.items():
        for w in words:
            if _matches(w, text, domain):
                return key, NICE_NAMES.get(w.strip(), default_name)
    return "general", "business"


# ---------- 2. Which problem is which? ----------
def issue_key(title: str) -> str:
    t = title.lower()
    for key, start in [("down", "website is down"), ("nosite", "no website"), ("error", "server error"),
                       ("error", "page error"), ("ssl", "broken or missing ssl"), ("ssl", "site not using https"),
                       ("speed", "very slow"), ("speed", "slow loading"), ("heavy", "heavy page"),
                       ("mobile", "not mobile"), ("title", "missing page title"), ("title", "weak page title"),
                       ("meta", "missing meta"), ("h1", "no main heading"), ("alt", "images missing"),
                       ("favicon", "no favicon"), ("copyright", "outdated copyright"), ("flash", "uses flash"),
                       ("oldcode", "outdated code"), ("oldcode", "outdated wordpress"),
                       ("contact", "no easy way to contact"), ("tel", "phone number not tap"),
                       ("chat", "no live chat"), ("broken", "broken links")]:
        if t.startswith(start):
            return key
    return "other"


BASE = {"critical": 100, "high": 60, "medium": 30, "low": 10}

# How much each problem matters for each kind of business (1.0 = normal)
WEIGHTS = {
    "home_services": {"tel": 4.0, "mobile": 1.5, "contact": 1.4, "speed": 1.3, "chat": 2.0, "meta": 1.1,
                      "title": 1.1, "copyright": 0.8, "alt": 0.6, "favicon": 0.5},
    "health": {"contact": 1.6, "ssl": 1.5, "mobile": 1.3, "chat": 2.0, "copyright": 1.2, "speed": 1.1,
               "tel": 1.6, "alt": 0.7, "favicon": 0.6},
    "solar": {"contact": 1.6, "title": 1.4, "meta": 1.4, "speed": 1.2, "chat": 1.8, "mobile": 1.2,
              "favicon": 0.5},
    "professional": {"ssl": 1.6, "contact": 1.4, "copyright": 1.5, "title": 1.3, "meta": 1.3, "chat": 1.2},
    "local_retail": {"mobile": 1.6, "tel": 2.5, "contact": 1.2, "speed": 1.2, "meta": 1.2},
    "general": {},
}

# Why each problem matters, in words that fit the business ({kind} = "roofing company", etc.)
WHY = {
    "home_services": {
        "tel": "mobile visitors can't tap your phone number to call you, and homeowners with an urgent problem "
               "usually call the first company that's easy to reach",
        "mobile": "the site isn't set up for phones, and most homeowners look for a {kind} on their phone",
        "contact": "there's no quick way to request an estimate, so interested homeowners leave without reaching you",
        "chat": "people with an urgent problem after hours can't get an answer, so they contact the next {kind}",
        "speed": "the site loads slowly, and homeowners comparing companies on their phone don't wait",
    },
    "health": {
        "contact": "there's no easy way for new patients to book or request an appointment online",
        "ssl": "browsers mark the site \"Not Secure\", which worries patients about sharing personal details",
        "chat": "patients can't get quick answers about treatments or booking after hours, so they book elsewhere",
        "mobile": "the site isn't set up for phones, where most patients look for a {kind}",
        "copyright": "the footer shows an old year, which can make patients wonder if the {kind} is still active",
        "tel": "patients on their phone can't tap your number to call and book",
    },
    "solar": {
        "contact": "there's no clear \"Get a free quote\" path, so homeowners who are ready to talk leave",
        "title": "the homepage is missing search basics, and homeowners research solar on Google for weeks",
        "meta": "there's no search description, so Google shows random text instead of your best pitch to homeowners researching solar",
        "chat": "homeowners can't get quick answers about savings or financing, so those leads go cold",
    },
    "professional": {
        "ssl": "browsers mark the site \"Not Secure\", and clients won't share sensitive details on it",
        "copyright": "the footer shows an old year, which makes a {kind} look inactive and hurts trust",
        "contact": "there's no simple way for a potential client to request a consultation",
    },
    "local_retail": {
        "tel": "customers on their phone can't tap your number to call you",
        "mobile": "the site isn't set up for phones, where most customers look you up",
    },
}


# ---------- 3. How Acme Agency would fix each problem (short, concrete, no promises of results) ----------
FIX = {
    "down": "get your site back online and keep an eye on it",
    "nosite": "build you a fast, SEO-ready website",
    "error": "fix the error so your homepage loads properly",
    "ssl": "add a proper security certificate so browsers show the padlock",
    "speed": "speed up your pages so they load quickly on phones",
    "heavy": "slim down the homepage so it loads fast on phones",
    "mobile": "make the site fully mobile-friendly",
    "title": "set up your Google search basics (page title and description)",
    "meta": "set up your Google search basics (page title and description)",
    "h1": "set up your Google search basics (page title and description)",
    "alt": "add image descriptions that help your Google ranking",
    "favicon": "add a browser-tab icon",
    "copyright": "refresh the footer and other outdated details",
    "flash": "replace the old Flash sections with modern ones that work everywhere",
    "oldcode": "update the outdated code that puts the site at risk",
    "contact": "add a clear \"Get a Free Quote\" form",
    "tel": "make your phone number tap-to-call",
    "chat": "set up an AI assistant that answers questions and captures leads 24/7",
    "broken": "fix the broken links",
}
FIX_BY_INDUSTRY = {
    "health": {"contact": "add simple online appointment booking",
               "chat": "set up an AI assistant that answers patient questions and books appointments 24/7"},
    "home_services": {"contact": "add a quick \"Request an Estimate\" form",
                      "chat": "set up an AI assistant that answers homeowners and books jobs, even at night"},
    "solar": {"contact": "add a clear \"Get a Free Solar Quote\" path",
              "chat": "set up an AI assistant that answers savings and financing questions 24/7"},
    "professional": {"contact": "add a simple \"Book a Consultation\" form"},
}


def fix_for(key: str, industry: str) -> str:
    return FIX_BY_INDUSTRY.get(industry, {}).get(key) or FIX.get(key, "")


def fixes_sentence(issues: list, industry: str, limit: int = 3) -> str:
    """'make the site fully mobile-friendly, add a clear quote form and fix the broken links'"""
    fixes = []
    for i in issues:
        f = fix_for(i["key"], industry)
        if f and f not in fixes:   # title/description/heading share one fix, so it's said once
            fixes.append(f)
        if len(fixes) == limit:
            break
    if not fixes:
        return ""
    return fixes[0] if len(fixes) == 1 else ", ".join(fixes[:-1]) + " and " + fixes[-1]


def rank_issues(lead: dict, audit: dict) -> dict:
    """Returns {"industry", "kind", "issues": [issue + impact + why_for_them + fix], most important first}."""
    industry, kind = detect_industry(lead)
    weights = WEIGHTS.get(industry, {})
    ranked = []
    for i in audit.get("issues", []):
        k = issue_key(i["title"])
        impact = BASE.get(i["severity"], 10) * weights.get(k, 1.0)
        if k in ("down", "nosite", "error"):
            impact = 1000  # nothing matters more than a site that doesn't work
        why = WHY.get(industry, {}).get(k)
        ranked.append({**i, "key": k, "impact": round(impact, 1),
                       "why_for_them": why.format(kind=kind) if why else "",
                       "fix": fix_for(k, industry)})
    ranked.sort(key=lambda x: -x["impact"])
    return {"industry": industry, "kind": kind, "issues": ranked}
