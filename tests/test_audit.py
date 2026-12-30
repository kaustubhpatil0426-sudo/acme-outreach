"""Website audit with fake websites: no real internet is used, so results are always the same."""
import pytest
import requests

import website_audit as wa

GOOD_PAGE = """<html><head><title>Riverside Roofing | Roof Repair in Austin</title>
<meta name="viewport" content="width=device-width"><meta name="description" content="Roof repair">
<link rel="icon" href="/favicon.png"></head><body><h1>Roof repair</h1>
<a href="/contact">Get a free quote</a> <a href="tel:+15550100">Call us</a>
<script src="https://widget.tawk.to/chat.js"></script><footer>© 2026 Riverside</footer></body></html>"""

BAD_PAGE = """<html><head></head><body><p>Welcome</p>
<script src="/js/jquery-1.4.2.min.js"></script><footer>Copyright 2014</footer></body></html>"""


class FakeResponse:
    def __init__(self, url, status=200, text="", headers=None):
        self.url, self.status_code, self.text = url, status, text
        self.content = text.encode()
        self.headers = headers if headers is not None else {"Content-Type": "text/html"}
        self.history = []


@pytest.fixture
def fake_site(monkeypatch):
    """Returns a function that makes every request get the given page."""
    def setup(page="", status=200, headers=None, fail=False):
        def get(url, **kw):
            if fail:
                raise requests.exceptions.ConnectionError("refused")
            if url.endswith("/favicon.ico"):
                return FakeResponse(url, 404, "", {"Content-Type": "text/html"})
            return FakeResponse(url, status, page, headers)
        monkeypatch.setattr(wa.requests, "get", get)
        monkeypatch.setattr(wa.requests, "head", lambda url, **kw: FakeResponse(url, 200))
        monkeypatch.setattr(wa, "_round_trip", lambda url: 0.05)
        monkeypatch.setattr(wa.time, "sleep", lambda s: None)
    return setup


def titles(audit):
    return {i["title"] for i in audit["issues"]}


@pytest.mark.parametrize("cell, expected", [
    ("example.com", "https://example.com"),
    ("http://example.com", "http://example.com"),
    ("  www.example.com, other.com ", "https://www.example.com"),
    ("n/a", ""), ("-", ""), ("owner@example.com", ""), ("nowebsite", ""),
])
def test_normalize_url(cell, expected):
    assert wa.normalize_url(cell) == expected


def test_no_website_listed():
    a = wa.audit_website("none")
    assert titles(a) == {"No website listed"} and wa.need_score(a) == 40


def test_good_site_has_no_serious_problems(fake_site):
    fake_site(GOOD_PAGE)
    a = wa.audit_website("riverside.example.com")
    assert a["reachable"] and "Uses HTTPS" in a["positives"]
    assert not [i for i in a["issues"] if i["severity"] in ("critical", "high")]
    assert wa.need_label(wa.need_score(a)) == "❄️ Cold"


def test_old_unfriendly_site_is_a_hot_lead(fake_site):
    fake_site(BAD_PAGE)
    found = titles(wa.audit_website("old.example.com"))
    for t in ("Not mobile-friendly", "Missing page title", "Outdated code libraries",
              "Outdated copyright year", "No easy way to contact or request a quote"):
        assert t in found
    assert wa.need_label(wa.need_score(wa.audit_website("old.example.com"))) == "🔥 Hot"


def test_bot_protected_site_is_not_judged(fake_site):
    fake_site("Just a moment...", status=403)
    a = wa.audit_website("protected.example.com")
    assert a.get("blocked") and a["issues"] == []
    assert "Could not check" in wa.summarize(a)


def test_error_page_stops_further_checks(fake_site):
    """An error page isn't the real site, so no invented 'missing title' etc."""
    fake_site("<html></html>", status=500)
    assert titles(wa.audit_website("broken.example.com")) == {"Server error (500)"}


def test_unreachable_site_is_reported_down(fake_site):
    fake_site(fail=True)
    a = wa.audit_website("gone.example.com")
    assert not a["reachable"] and titles(a) == {"Website is down or unreachable"}


def test_need_score_rules():
    low = [{"severity": "low", "title": f"x{i}"} for i in range(10)]
    assert wa.need_score({"issues": low}) == 9                 # small things alone can't make it Hot
    many = [{"severity": "critical", "title": "x"}] * 4
    assert wa.need_score({"issues": many}) == 100               # capped at 100
    assert [wa.need_label(s) for s in (40, 20, 19)] == ["🔥 Hot", "🌤️ Warm", "❄️ Cold"]


def test_summary_lists_most_serious_first():
    a = {"issues": [{"severity": "low", "title": "No favicon"}, {"severity": "critical", "title": "Down"}]}
    assert wa.summarize(a).startswith("[CRITICAL] Down")
