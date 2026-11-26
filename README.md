# EduBridge

EduBridge is a Flask and SQLite student support platform for discovering a small catalog of official-source scholarship schemes, comparing published criteria with a private student profile, saving opportunities, tracking application progress, and asking Gemini for education, career, and catalog-grounded scholarship guidance.

It is an academic project and local development application. Its eligibility results are guidance, not a provider decision or an application submission.

## Features

- Google OpenID Connect sign-in with verified email addresses and protected student pages.
- Private profile creation and editing, with server-side validation and profile completion guidance.
- Search and filters for education level, state, category, scholarship type, income fit, and deadline.
- A deterministic eligibility comparison with “Likely eligible”, “Potential match”, and “Criteria not met” outcomes. It handles known profile mismatches, missing details, rule warnings, and explicitly catalogued age/marks/CGPA thresholds.
- Account-specific saved scholarships and an application tracker with status, deadline, submission date, reference, and private notes.
- Dashboard counts and upcoming/overdue tracker deadlines from SQLite records.
- Gemini chat through Google’s `google-genai` SDK. It can give general career and education guidance, including skill roadmaps, while scholarship-specific facts come only from the EduBridge catalog and eligibility engine. Relevant stored education details, profile comparisons, saved scholarships, and tracker statuses are selected per request. Conversation history and delete actions are account-scoped.
- Responsive templates, accessible focus styles and skip navigation, reduced-motion support, validation feedback, and mobile navigation.

EduBridge currently includes five named central schemes (AICTE Pragati and Saksham for degree and diploma students, and PM-YASASVI Top Class College Education) plus a Karnataka SSP directory record. This is not an exhaustive scholarship catalog. The current NSP listings were checked on 14 November 2026 and show a 30 November 2026 student application deadline for the named 2026–27 entries. Linked AICTE scheme guidelines are dated 2020–21; the Top Class College guideline is amended from 2023–24. The app flags current notices, institutional approval, documents, merit/slots, and other rules that it cannot verify from a profile.

## Project layout

```text
.
├── app.py
├── config.py
├── extensions.py
├── models.py
├── routes/
├── services/
├── data/scholarships.json
├── docs/
├── templates/
├── static/
│   ├── css/style.css
│   ├── css/accessibility.css
│   └── js/app.js
├── tests/
├── requirements.txt
└── .env.example
```

`docs/` contains the project overview, architecture, database, security, testing, audit, demo script, and viva preparation notes.

## Run on macOS

In VS Code, open the EduBridge project folder and run:

```bash
cd "/Users/mohammednoumanmn/Documents/Codex/2026-11-13/project-edubridge-full-stack-scholarship-discovery"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

For a fresh copy only, create `.env` from `.env.example`, then set a persistent random `SECRET_KEY`. Do not replace an existing `.env`, commit it, or paste its values into chat. The application loads the project-root `.env` beside `app.py`.

Start the local development server:

```bash
source .venv/bin/activate
flask --app app run --debug --host 127.0.0.1
```

Open <http://127.0.0.1:5000>. Stop with `Ctrl+C`. The Flask development server and debug mode are for local development only, not public deployment.

## Google OAuth setup

1. In [Google Cloud Console](https://console.cloud.google.com/), configure the Google Auth Platform consent screen. Add your account as a test user while the consent screen is in testing mode.
2. Create an OAuth client with type **Web application**.
3. Add authorized JavaScript origin `http://127.0.0.1:5000` and redirect URI `http://127.0.0.1:5000/auth/google/callback`.
4. Add non-empty `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` assignments to the project-root `.env`; restart Flask.

Use `127.0.0.1` consistently rather than switching between it and `localhost`. EduBridge accepts a Google account only when Google returns a verified email address. EduBridge never collects the Google password.

## Gemini assistant setup

Create a key in [Google AI Studio](https://aistudio.google.com/) and add these assignments to the existing root `.env` without replacing the file:

```dotenv
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash-lite
AI_TIMEOUT_SECONDS=30
AI_REQUESTS_PER_MINUTE=8
```

The API key stays on the Flask server. `GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`; if a different configured model returns HTTP 504 or `DEADLINE_EXCEEDED`, EduBridge retries once with that fallback model. When the fallback is already configured, no duplicate retry is made. The terminal logs only bounded exception/status metadata. Tests mock SDK responses and do not make paid requests. Restart Flask after editing `.env`.

Assistant messages are sent to Google Gemini with a limited context packet. Career guidance uses available education fields such as course and academic year; the profile does not store skills, interests, or career goals, so the assistant asks for them when needed. EduBridge does not send OAuth credentials, application references, or tracker notes. Scholarship facts are limited to the local catalog. Read Google’s privacy and retention terms before using real student information.

## Database and scholarship catalog

The app initializes `instance/edubridge.sqlite3` and synchronizes `data/scholarships.json` on startup. Synchronization is idempotent: records are matched by provider and name and updated; student accounts, profiles, bookmarks, applications, and conversations are not deleted by catalog sync. The existing SQLite application-tracker migration preserves records and maps earlier status labels.

Catalog entries keep application portals and information links separate. URLs must use HTTPS and an approved official NSP or Karnataka SSP host. Each record has source URLs, a source-check date, a verification flag, eligibility metadata, and a cycle deadline when one has been confirmed. Update catalog details only after checking current official notices. Missing or uncertain information should remain flagged; do not infer values or describe this small catalog as exhaustive.

Primary official references:

- [National Scholarship Portal 2026–27 listings](https://scholarships.gov.in/ciolt/All-Scholarships)
- [Karnataka State Scholarship Portal](https://ssp.postmatric.karnataka.gov.in)
- [AICTE Pragati degree guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2010_G.pdf)
- [AICTE Pragati diploma guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2011_G.pdf)
- [AICTE Saksham degree guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2012_G.pdf)
- [AICTE Saksham diploma guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2013_G.pdf)
- [PM-YASASVI Top Class College guideline](https://scholarships.gov.in/public/schemeGuidelines/ApprovedmodifieddraftofTopClassCollege.pdf)

## Eligibility interpretation

The rules service compares only criteria stored in the catalog and profile fields. Income limits are inclusive at the boundary. Age bounds, percentage marks, and CGPA are checked only when a specific corresponding threshold exists in a record; no threshold is inferred from a merit-based selection rule. Course text matching uses whole terms and still requires provider confirmation where course/institution approval cannot be established.

A conflict with a known rule is “Criteria not met”. Missing values, unstructured criteria, unverified catalog entries, older guidelines, or provider checks that the profile cannot establish remain “Potential match”. A “Likely eligible” result is only a comparison against structured catalog rules. The provider makes the final decision.

## Tests and checks

Activate the virtual environment first:

```bash
source .venv/bin/activate
PYTHONWARNINGS=ignore python -m unittest discover -s tests -v
python -m compileall -q app.py config.py extensions.py models.py routes services tests
node --check static/js/app.js
flask --app app routes
```

The suite covers OAuth callback handling, authentication and protected routes, profile validation, catalog sync and URL validation, scholarship filters, eligibility boundaries/missing rules, saved-record and tracker ownership, tracker migration, dashboard data, assistant context isolation/history/deletion/CSRF/rate limiting, safe provider failures, and Gemini fallback behavior. Gemini calls are mocked in tests.

## Security controls and known limitations

- Flask signed sessions use HTTP-only cookies and `SameSite=Lax`; configure a persistent random `SECRET_KEY`. Set `COOKIE_SECURE=true` when serving over HTTPS.
- Protected pages and write actions use authentication, ownership filters, and session CSRF tokens. Authenticated responses are marked `private, no-store`; basic browser security headers are set.
- ORM queries use parameterized SQL. Jinja escaping and JavaScript `textContent` protect user-visible text. Catalog URLs are allowlisted before sync.
- Chat has a per-account one-minute request limit and message size limit. It sends relevant student context to Google; this is not a local-only AI system.
- This project has no distributed rate limiter, external database, automated backups, operational monitoring, formal migration history, or independent penetration test. Its local SQLite migration covers the tracker change only.
- The scheme catalog is small and manually maintained. Current provider notices, institution lists, available slots, document verification, and scholarship decisions require official confirmation.
- The app does not submit applications or contact providers. Settings currently show account/privacy information and shortcuts; persistent preferences are not implemented.
- Legacy `/workspace/<feature>` links redirect to the matching active page; unknown feature names return 404.

More implementation detail is in [the audit](docs/STAGE5_AUDIT.md), [security notes](docs/SECURITY.md), [testing guide](docs/TESTING.md), and the other files in `docs/`.
