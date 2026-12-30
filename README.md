# Acme Outreach: Website Audit + Cold Email Automation

A Streamlit app for small agencies that sell website and AI services. It checks each
prospect's website for real problems, ranks which leads are worth contacting, writes a
personal email based **only on problems it actually found**, and sends it after a human
approves it.

> "Acme Agency" is a made-up company used for this demo. Put your own details in **Settings**.

## What it does

1. **Import leads** from Excel. Column names are guessed automatically ("Business Name", "E-mail", ...).
2. **Audit every website**: HTTPS/SSL, speed, mobile-friendliness, page title and meta description,
   broken links, outdated code (old jQuery, WordPress, Flash), contact forms, tap-to-call and more.
   Bot-protected sites are marked "could not check" instead of being judged wrongly.
3. **Score and rank**: a 0-100 "need score" (Hot / Warm / Cold) and a priority with plain-English reasons.
   Problems are ordered by what matters most for *that* kind of business (for example, a roofer loses
   calls without tap-to-call, and a dentist loses patients without online booking).
4. **Write the email**: a free template writer (no API key needed) with five email styles, or an AI
   writer (Claude or DeepSeek). It never mentions a problem the audit didn't find.
5. **Review and approve**: nothing is sent until you approve it.
6. **Send safely** through Gmail/Outlook SMTP, with a daily limit, a delay between emails, a
   do-not-contact list, a "never email the same address twice" rule, and a CAN-SPAM footer
   (postal address + opt-out) on every email.
7. **Test mode**: a separate practice campaign that can only send to your own addresses.

## Tech

- **Python, Streamlit, pandas**, Altair charts
- **SQLite** storage: transactional saves (a failed save changes nothing), WAL mode, one active
  campaign per mode enforced by a unique index, and a one-time automatic import of older JSON data
- **requests + BeautifulSoup** for the website audit
- **pytest**: 61 tests covering storage, the audit (with fake websites, so no internet is needed),
  email writing, lead ranking and sending helpers

## Project layout

| File | What it does |
|---|---|
| `app.py` | The Streamlit user interface (4 steps: add leads, leads, review, send) |
| `storage.py` | SQLite database: campaigns, leads, send log, history, settings |
| `website_audit.py` | Checks a website and calculates the need score |
| `issue_ranker.py` | Detects the business type and ranks problems for it |
| `priority.py` | Important / Maybe / Not important, with reasons |
| `template_writer.py` | Free, no-AI email writer |
| `email_writer.py`, `deepseek_writer.py` | Optional AI email writers |
| `email_sender.py` | SMTP sending, BCC, test-mode safety |
| `tests/` | Automated tests |

## Run it (Windows)

1. Install **Python 3.11+** from python.org (tick "Add to PATH").
2. Double-click **run.bat**. The first run installs everything and opens the app in your browser.
3. Open the new **.env** file and fill in your sending email account:
   - **Gmail:** turn on 2-Step Verification, then create an App Password at
     https://myaccount.google.com/apppasswords
   - An AI key is optional. The free template writer works without one.
4. Re-run **run.bat**, then fill in **Settings** (your name, signature, company address).
5. Try it with `sample_leads.xlsx` (fake addresses) in **Test mode** first.

On Mac/Linux: `python -m venv .venv`, `.venv/bin/pip install -r requirements.txt`, `.venv/bin/streamlit run app.py`.

## Run the tests

```
pip install -r requirements-dev.txt
python -m pytest
```

## Use it responsibly

- Start with 20-40 emails a day from one account and increase slowly.
- Only email businesses where you have a genuine reason to contact them.
- If someone replies "unsubscribe", add them to **Settings → Do-not-contact list** right away.
- Never commit your `.env` file. It holds your email password.

## License

MIT. See [LICENSE](LICENSE).
