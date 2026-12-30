"""Email writing, industry detection, lead priority and sending helpers (no emails are sent)."""
import json

import pytest

import storage
from email_sender import parse_bcc
from email_writer import add_footer
from issue_ranker import detect_industry, rank_issues
from priority import IMPORTANT, MAYBE, NOT_CHECKED, NOT_IMPORTANT, domain_of, lead_priority
from template_writer import _short_name, choose_style, first_name, write_email_template

PROFILE = {**storage.DEFAULT_PROFILE, "signature": "Best,\nTest Sender", "physical_address": "1 Test St, Austin TX"}
MOBILE = {"severity": "high", "title": "Not mobile-friendly", "detail": ""}
DOWN = {"severity": "critical", "title": "Website is down or unreachable", "detail": ""}
CONTACT = {"severity": "high", "title": "No easy way to contact or request a quote", "detail": ""}


# ---------- names ----------
@pytest.mark.parametrize("contact, company, expected", [
    ("john smith", "", "John"),
    ("Dr. Patel", "", "Dr. Patel"),
    ("Charlotte Pro Roofing's", "", ""),        # a business, not a person
    ("Acme Roofing LLC", "", ""),
    ("info@acme.com", "", ""),
    ("Acme", "Acme", ""),                      # same as the company name
    ("", "", ""),
])
def test_first_name(contact, company, expected):
    assert first_name(contact, company) == expected


@pytest.mark.parametrize("company, expected", [
    ("Sunstate Mechanical Contractors, Inc.", "Sunstate Mechanical Contractors"),
    ("Peak Roofing LLC", "Peak Roofing"),
    ("Bright Solar - Solar Panel Repair and Installation", "Bright Solar"),
    ("Riverview Dental", "Riverview Dental"),
])
def test_short_name_for_subjects(company, expected):
    assert _short_name(company) == expected


# ---------- industry + ranking ----------
@pytest.mark.parametrize("company, website, industry", [
    ("Peak Roofing", "", "home_services"),
    ("Smile Dental Care", "", "health"),
    ("Green Lawn Services", "", "home_services"),   # "lawn" must not be read as "law"
    ("Smith & Jones Law", "", "professional"),
    ("HS Group", "https://hsroofing.example.com", "home_services"),
    ("Blue Widget Co", "", "general"),
])
def test_detect_industry(company, website, industry):
    assert detect_industry({"company": company, "website": website})[0] == industry


def test_a_dead_website_always_ranks_first():
    r = rank_issues({"company": "Peak Roofing"}, {"issues": [MOBILE, DOWN]})
    assert r["issues"][0]["key"] == "down"


# ---------- template email ----------
def lead(**kw):
    return {"company": "Peak Roofing LLC", "contact_name": "john smith", "email": "john@example.com",
            "website": "peak.example.com", **kw}


def test_template_email_is_personal_and_signed():
    e = write_email_template(lead(), {"issues": [MOBILE, CONTACT]}, PROFILE)
    assert e.body.startswith("Hi John,")
    assert e.body.rstrip().endswith("Best,\nTest Sender")
    assert "LLC" not in e.subject and "Peak Roofing" in e.subject
    assert "!" not in e.subject and e.subject == e.subject.strip()


def test_template_email_is_repeatable():
    """The same lead always gets the same email, so a re-run doesn't surprise anyone."""
    audit = {"issues": [MOBILE, CONTACT]}
    assert write_email_template(lead(), audit, PROFILE) == write_email_template(lead(), audit, PROFILE)


def test_email_style_matches_the_problem():
    assert choose_style(lead(), {"issues": [DOWN]}) == "urgent"
    assert choose_style(lead(), {"issues": []}) == "ai_idea"


def test_only_found_problems_are_mentioned():
    body = write_email_template(lead(), {"issues": [MOBILE]}, PROFILE).body.lower()
    assert "phone" in body                      # the mobile problem
    assert "not secure" not in body             # never claims a problem that wasn't found


# ---------- legal footer + sending helpers ----------
def test_footer_has_address_and_opt_out():
    out = add_footer("Hello", PROFILE)
    assert "1 Test St, Austin TX" in out and "unsubscribe" in out.lower()


def test_parse_bcc():
    assert parse_bcc("a@example.com; b@example.com\nnot-an-email, ") == ["a@example.com", "b@example.com"]
    assert parse_bcc("") == []


@pytest.mark.parametrize("email, ok", [
    ("owner@example.com", True), ("a.b+c@sub.example.co", True),
    ("no-at-sign.com", False), ("two@@example.com", False), ("x@y", False), ("", False),
])
def test_valid_email(email, ok):
    assert storage.valid_email(email) is ok


def test_guess_excel_columns():
    m = storage.guess_mapping(["Business Name", "Website URL", "E-mail", "Owner", "Phone Number", "Notes"])
    assert m == {"company": "Business Name", "website": "Website URL", "email": "E-mail",
                 "contact_name": "Owner", "phone": "Phone Number", "notes": "Notes"}


# ---------- lead priority ----------
def test_priority_rules():
    assert lead_priority({"audit": ""}, {})[0] == NOT_CHECKED
    hot = {"audit": json.dumps({"issues": [DOWN, MOBILE]}), "need_score": 60}
    assert lead_priority(hot, {})[0] == MAYBE                  # site down: check they're still open
    good = {"audit": json.dumps({"issues": [MOBILE, CONTACT]}), "need_score": 50}
    assert lead_priority(good, {})[0] == IMPORTANT
    fine = {"audit": json.dumps({"issues": []}), "need_score": 0}
    assert lead_priority(fine, {})[0] == NOT_IMPORTANT
    blocked = {"audit": json.dumps({"issues": [], "blocked": True}), "need_score": 80}
    assert lead_priority(blocked, {})[0] == MAYBE


def test_domain_of():
    assert domain_of("https://www.Example.com:8080/page") == "example.com"
    assert domain_of("example.com") == "example.com" and domain_of("") == ""
