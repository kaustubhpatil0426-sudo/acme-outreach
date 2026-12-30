"""
Uses Claude to write one personalized outreach email per lead,
based ONLY on the problems the website audit actually found.
"""
import json
import os

import anthropic
from pydantic import BaseModel

MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")


class Email(BaseModel):
    subject: str
    body: str


SYSTEM_PROMPT = """You write short, professional cold outreach emails for {company_name}, \
a US-facing agency that builds websites, AI automation and custom software.

About {company_name}:
{company_about}

Services we offer:
{services}

How to write the email:
- Address the owner by owner_first_name if it is given, otherwise "Hi there".
- Open with one specific, genuine observation about THEIR website.
- Mention the 2-3 most important problems in plain, non-technical language. The problems are already \
ranked for this type of business: use the FIRST ones, in that order, and use "why_it_matters_for_this_business" \
when given to explain what each costs them (lost customers, lower Google ranking, lost trust).
- Say in one sentence exactly how {company_name} would fix the problems you mentioned, using \
"how_we_would_fix_it" (e.g. "we'd make the site mobile-friendly and add a quote form"). Never promise \
specific results, numbers or timelines.{intro_rule}
- End with one low-pressure call to action: a free 15-minute call or a free full website report.
- Don't make it all about the website. {company_name} is an AI consulting partner: use the website findings \
as a short opener (at most 2 problems), then add ONE sentence on how AI automation or custom software could \
help their wider business (e.g. "Beyond the website, we build AI that follows up on every estimate \
automatically"), using their business type. Never promise numbers or results.
- Use the shape given in "suggested_style": urgent = one serious problem stated in the first sentence; \
story = open with a one-sentence picture of their customer, then the problems as "-" bullets; \
quick_wins = "I found N quick wins" then "-" bullets; compliment = one genuine compliment taken ONLY from \
things_already_good, then the one problem; ai_idea = a light idea about an AI assistant.
- Make it quick to read: the first sentence must state their main problem or idea, short paragraphs \
(1-3 sentences), at most 3 bullets of your own, 70-130 words in the body (not counting the "how we can help" section).
- The subject line must name their main problem or idea (e.g. "Riverview Dental: online booking").
- Plain text, no markdown, no bullet symbols other than "-".
- Friendly, confident and respectful. Never insult their site, never use hype, \
never invent facts, numbers, clients or results that are not given to you.
- Only mention problems listed in the audit findings. If the audit found nothing serious, \
write a lighter email offering AI automation or a free review.
- Subject line: under 8 words, specific to their business, no clickbait, no ALL CAPS.
- Sign off with exactly:
{signature}
- Do NOT add an unsubscribe line or address; that is added automatically.
"""


def build_system_prompt(profile: dict) -> str:
    return SYSTEM_PROMPT.format(
        company_name=profile.get("company_name", "Acme Agency"),
        company_about=profile.get("company_about", ""),
        services=profile.get("services", ""),
        signature=profile.get("signature", ""),
        intro_rule=("\n- In that same part (after the problems, never at the start), introduce us in ONE short "
                    f"phrase using exactly this fact: \"{profile['intro_line'].strip()}\". Do not add other claims about us."
                    if profile.get("intro_line", "").strip() else "")
                   + ("\n- Right after that, add this sentence once, word for word: "
                      f"\"{profile['proof_line'].strip()}\""
                      if profile.get("proof_line", "").strip() else "")
                   + ("\n- After the fixes and before the call to action, include this \"how we can help\" section. "
                      "Keep every service and its meaning, but make it unique to this client: put the service "
                      "that fits their problems first, add a short example from their kind of business to each "
                      "bullet (e.g. \"like answering homeowners after hours\"), and you may rephrase the heading "
                      f"to mention their business. Never add services or claims that aren't listed:\n"
                      f"{profile['help_block'].strip()}"
                      if profile.get("help_block", "").strip() else ""),
    )


def build_user_message(lead: dict, audit: dict) -> str:
    """The facts about one lead, shared by every AI writer (Claude, DeepSeek)."""
    from template_writer import first_name as _first_name, choose_style as _choose_style  # avoids a cycle
    from issue_ranker import rank_issues
    ranked = rank_issues(lead, audit)  # problems ordered by impact for THIS kind of business

    lead_info = {
        "business_name": lead.get("company", ""),
        "owner_first_name": _first_name(lead.get("contact_name", ""), lead.get("company", "")),
        "website": lead.get("website", ""),
        "notes_from_our_lead_sheet": lead.get("notes", ""),
    }
    audit_info = {
        "site_loaded": audit.get("reachable"),
        "estimated_load_seconds_for_us_visitor": audit.get("est_local_seconds"),
        "business_type": ranked["kind"],
        "suggested_style": _choose_style(lead, audit),
        "problems_found_most_important_first": [
            {"problem": i["title"], "severity": i["severity"], "detail": i["detail"],
             "why_it_matters_for_this_business": i["why_for_them"],
             "how_we_would_fix_it": i["fix"]} for i in ranked["issues"]],
        "things_already_good": audit.get("positives", []),
    }
    return ("Write the outreach email for this lead.\n\n"
            f"LEAD:\n{json.dumps(lead_info, indent=2)}\n\n"
            f"WEBSITE AUDIT FINDINGS:\n{json.dumps(audit_info, indent=2)}")


def write_email(lead: dict, audit: dict, profile: dict, client: anthropic.Anthropic | None = None) -> Email:
    client = client or anthropic.Anthropic()
    response = client.messages.parse(
        model=MODEL,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=build_system_prompt(profile),
        messages=[{"role": "user", "content": build_user_message(lead, audit)}],
        output_format=Email,
    )

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write this email.")
    if response.parsed_output is None:
        raise RuntimeError(f"No email returned (stop reason: {response.stop_reason}).")
    return response.parsed_output


def add_footer(body: str, profile: dict) -> str:
    """CAN-SPAM: every commercial email needs a physical address and an opt-out."""
    # The two things US law (CAN-SPAM) requires: the company's postal address and a clear way to opt out.
    footer = (
        "\n\n--\n"
        f"{profile.get('company_name', 'Acme Agency')} | {profile.get('physical_address', '')}\n"
        "Not interested? Just reply \"unsubscribe\" and we won't email you again."
    )
    return body.rstrip() + footer
