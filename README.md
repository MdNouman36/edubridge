# EduBridge

EduBridge is a Flask and SQLite student support platform for discovering a small catalog of official-source scholarship schemes, comparing published criteria with a private student profile, saving opportunities, tracking application progress, and asking Gemini for education, career, and catalog-grounded scholarship guidance.

It is an academic project and local development application. Its eligibility results are guidance, not a provider decision or an application submission.

## Features

- Google OpenID Connect and email/password sign-in. Password accounts require email verification; Google accounts remain separate unless they already share the exact Google subject.
- Optional server-allowlisted admin dashboard for live platform counts and scholarship catalog management. No admin account is granted by default.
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
│   ├── js/app.js
│   └── js/auth.js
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

For the local email-link configuration on port 5001, start with:

```bash
flask --app app run --debug --host 127.0.0.1 --port 5001
```

Open <http://127.0.0.1:5001>. Stop with `Ctrl+C`. The Flask development server and debug mode are for local development only, not public deployment.
`python app.py` is also supported and uses `PORT` when set, otherwise the port in `AUTH_PUBLIC_BASE_URL`, then 5000.

## Google OAuth setup

1. In [Google Cloud Console](https://console.cloud.google.com/), configure the Google Auth Platform consent screen. Add your account as a test user while the consent screen is in testing mode.
2. Create an OAuth client with type **Web application**.
3. Add authorized JavaScript origin `http://127.0.0.1:5001` and redirect URI `http://127.0.0.1:5001/auth/google/callback` for the port 5001 local server.
4. Add non-empty `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` assignments to the project-root `.env`; restart Flask.

Use `127.0.0.1` consistently rather than switching between it and `localhost`. EduBridge accepts a Google account only when Google returns a verified email address. EduBridge never collects the Google password.

## Email/password authentication

Registration, password login, email verification, and password recovery are available alongside Google sign-in. Passwords are hashed with Werkzeug `scrypt`; verification and reset tokens are random, expiring, single-use values whose SHA-256 digests are stored in SQLite. Verification/reset tokens are carried in URL fragments, removed from browser history by `static/js/auth.js`, and submitted through CSRF-protected forms. A password reset increments `auth_version`, invalidating existing sessions on their next request. Google sign-in remains available for Google accounts; email/password access is added only through an explicit, verified password setup flow. EduBridge does not automatically link Google identities by matching email.

Authentication email uses the selected server-side provider: Resend's HTTPS email API or authenticated SMTP. EduBridge does not provide a console email backend. `AUTH_EMAIL_BACKEND=resend` selects Resend; `AUTH_EMAIL_BACKEND=smtp` selects SMTP. SMTP remains available as a manual fallback; EduBridge does not automatically send through both providers because a provider timeout can occur after it accepted a message. The optional local-only Mailpit mode below captures SMTP messages during development and is not real delivery. Credentials are read server-side from `.env`, never sent to the browser, and never written to logs. Email links use `AUTH_PUBLIC_BASE_URL`, never the incoming request host.

```dotenv
AUTH_EMAIL_BACKEND=smtp
AUTH_PUBLIC_BASE_URL=http://127.0.0.1:5001
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=your.gmail.address@gmail.com
SMTP_PASSWORD=your-16-character-gmail-app-password
SMTP_FROM_ADDRESS=your.gmail.address@gmail.com
SMTP_USE_TLS=true
SMTP_USE_SSL=false
SMTP_TIMEOUT_SECONDS=20
```

Replace the sample account and password in your local `.env`; do not commit or share the App Password. To create one, enable [2-Step Verification](https://support.google.com/accounts/answer/185839) on the sending Google Account, then open [Google's App Passwords page](https://myaccount.google.com/apppasswords), sign in again if prompted, create an App Password for EduBridge, and put it in `SMTP_PASSWORD`. Google says App Passwords require 2-Step Verification and may be unavailable for some work/school accounts, Advanced Protection accounts, or accounts using only security keys; see [Google Account Help](https://support.google.com/accounts/answer/185833). If the App Password option is unavailable, use an SMTP provider that supports authenticated SMTP rather than your Google Account password.

#### Isolated real Gmail delivery test

After setting the Gmail SMTP values in `.env`, stop the old Flask process. This command explicitly selects SMTP, disables the Mailpit override, and directs the app to a new temporary SQLite file while still loading SMTP credentials from `.env`:

```bash
AUTH_TEST_DIR="$(mktemp -d -t edubridge-gmail-auth)"
AUTH_EMAIL_BACKEND=smtp \
EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE=0 \
SMTP_TIMEOUT_SECONDS=20 \
DATABASE_URL="sqlite:///${AUTH_TEST_DIR}/edubridge.sqlite3" \
APP_ENV=development \
.venv/bin/flask --app app run --host 127.0.0.1 --port 5001
```

Register using an inbox you control, open the actual verification email, verify the address, and sign in. Then request a password reset, follow the received link, change the password, and confirm that only the new password logs in. This test sends real mail but writes accounts and tokens only to the temporary database. `127.0.0.1` links work from the same computer running EduBridge.

### Resend API backend

Resend uses `POST https://api.resend.com/emails` with bearer authentication. EduBridge sends the message as plain text and uses the account's stored email as the sole recipient. The API key is server-side only. To configure it, create a Resend account, add a sending domain you control, publish the exact DNS records Resend displays, and wait until that domain is marked verified. Create an API key, then set these values in your local `.env`:

```dotenv
AUTH_EMAIL_BACKEND=resend
AUTH_PUBLIC_BASE_URL=http://127.0.0.1:5001
RESEND_API_KEY=re_your_private_api_key
RESEND_FROM_ADDRESS=EduBridge <auth@your-verified-domain.example>
AUTH_EMAIL_TIMEOUT_SECONDS=10
```

Use a sender address under the verified domain and do not put the key in source control, browser code, or logs. Resend's [send-email API reference](https://resend.com/docs/api-reference/emails/send-email) describes the request; its [domain setup guide](https://resend.com/docs/dashboard/domains/introduction) explains domain verification. SMTP remains unchanged and selectable by setting `AUTH_EMAIL_BACKEND=smtp` and configuring the SMTP variables above. There is no automatic cross-provider failover.

#### Real inbox test with Resend

After entering the Resend values yourself in `.env`, confirm `AUTH_PUBLIC_BASE_URL` is the correct URL for the browser that will open the link. For this same-machine local test, use `http://127.0.0.1:5001`. Stop any existing Flask process, then start a fresh isolated test database while allowing Flask to load the Resend configuration from `.env`:

```bash
AUTH_TEST_DIR="$(mktemp -d -t edubridge-resend-auth)"
APP_ENV=development \
DATABASE_URL="sqlite:///${AUTH_TEST_DIR}/edubridge.sqlite3" \
EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE=0 \
.venv/bin/flask --app app run --host 127.0.0.1 --port 5001
```

Register with an address whose inbox you can check. Confirm the verification email arrives, follow its link, and sign in. Then request a password reset, confirm that email arrives at the same registered address, complete the reset, and verify the new password works while the old one is rejected. This uses a temporary SQLite file, not the configured student database. Resend's API success means the provider accepted the request; checking the recipient inbox (and Resend's email event page if needed) verifies actual delivery. The local Mailpit switch is explicitly set to `0`, so this test does not capture messages locally.

Registration verification, resend verification, password recovery, and password setup for verified Google accounts all use the selected provider and the account's registered email address. Public responses remain enumeration-resistant and explicitly do not confirm delivery; failures log only a provider, protocol phase, status or exception class, never credentials, response bodies, message contents, recipient addresses, or tokens. A provider's accepted response means it accepted the send request; verify actual inbox delivery separately. The endpoints retain database-backed rate limits.

### Safely test registration when Gmail SMTP is unavailable

Password sign-in is intentionally refused until the one-time verification token is consumed. If SMTP accepts a connection but then disconnects, EduBridge keeps the account unverified and does not claim that mail arrived. The existing **Resend verification** flow can issue a fresh token after delivery is available again.

For a local end-to-end test without Gmail credentials or real email delivery, use [Mailpit](https://mailpit.axllent.org/docs/install/docker/), a local SMTP catcher. It listens on SMTP port 1025 and its inbox UI on port 8025. In one terminal, run it bound only to loopback:

```bash
docker run --rm --name edubridge-mailpit \
  -p 127.0.0.1:1025:1025 \
  -p 127.0.0.1:8025:8025 \
  axllent/mailpit
```

In another terminal, start EduBridge with the opt-in local capture switch:

```bash
EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE=1 \
  .venv/bin/flask --app app run --host 127.0.0.1 --port 5001
```

This development-only switch overrides SMTP settings in memory to use `127.0.0.1:1025`; it does not edit `.env` and fails closed if `APP_ENV=production`. Flask startup initializes schemas and synchronizes the catalog, and registration writes an account, so use a fresh temporary database for this test instead of the configured live database. In a second terminal, run:

```bash
AUTH_TEST_DIR="$(mktemp -d -t edubridge-auth-flow)"
EDUBRIDGE_SKIP_DOTENV=1 \
APP_ENV=development \
DATABASE_URL="sqlite:///${AUTH_TEST_DIR}/edubridge.sqlite3" \
EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE=1 \
.venv/bin/flask --app app run --host 127.0.0.1 --port 5001
```

This isolates the test from the root `.env` and existing database; startup initialization and any additive schema work apply only to that new temporary file. Open [EduBridge](http://127.0.0.1:5001) and [Mailpit](http://127.0.0.1:8025), register with a test address, open the captured message, follow its verification link, click **Verify email**, then sign in with the same password. The message is captured locally and is not delivered to an external inbox. Stop EduBridge and Mailpit with Ctrl+C when finished. The official Mailpit Docker setup uses SMTP port 1025 and web UI port 8025, as shown in its [Docker documentation](https://mailpit.axllent.org/docs/install/docker/).

For Gmail delivery failures, the Flask terminal records only the SMTP phase (`connect`, `ehlo`, `starttls`, `ehlo_after_tls`, `authentication`, or `send`) and exception class. It deliberately omits server response text, credentials, recipients, message bodies, and tokens. A `SMTPServerDisconnected` report identifies where the peer closed the connection; the safe local Mailpit path can confirm registration and verification independently of Gmail transport.

Existing Google-only accounts remain passwordless until the account owner signs in with Google and requests a password setup link from **Forgot password?**. Google must return a verified email; the user must then open the emailed one-time link and choose a password. This is an explicit email-confirmed setup step and does not merge a different Google identity into an account. Existing accounts are not marked verified by migration.

### Authentication V2 schema migration

Authentication V2 adds nullable Google subject/password fields, email verification time, session auth version, hashed authentication-token records, HMAC rate-limit buckets, and a normalized-email uniqueness index. The migration preserves existing user IDs and dependent records. Existing databases are never silently rebuilt at startup: startup refuses to open a database with pending Auth V2 columns and asks for an explicit backup and migration. The migration was exercised against the dedicated `auth_v2_test` fixture. For the normal default database, first create a fresh verified backup, then migrate that exact file:

```bash
.venv/bin/python scripts/backup_sqlite.py
.venv/bin/python scripts/migrate_auth_v2.py \
  --database instance/edubridge.sqlite3 \
  --backup-manifest backups/backup_manifest.json
```

If the existing `.env` configures a different SQLite path, substitute that exact database path for `--database`; do not change `.env` for the migration. The same migration command is idempotent. The repository test suite sets an in-memory database and disables `.env` loading, so it does not migrate the working database or read its secrets.

## Admin dashboard setup

Add one or more administrator Google account email addresses to the existing project-root `.env`, separated by commas:

```dotenv
ADMIN_EMAILS=scholarship-admin@example.edu,backup-admin@example.edu
```

Use the same verified Google account email used to sign in. Access is checked on the server for every admin request; an empty value disables admin access. Restart Flask after changing the allowlist. The Admin Portal starts at `/admin/` and uses the same account and SQLite database as the student workspace. Its separate sidebar includes overview, users, scholarships, analytics, activity logs, security, and health. There is no in-app administrator role editor.

Before a schema-changing restart on an existing database, create a verified backup:

```bash
.venv/bin/python scripts/backup_sqlite.py
```

The startup migration requires a verified backup manifest before adding the Admin Control Center schema to an existing database. Account suspension blocks student and admin routes on the next request and also prevents new Google sign-ins. Successful scholarship and account access changes are committed with their audit event. Scholarship edits remain in SQLite across catalog synchronization. Official application and information links must use the approved HTTPS NSP or Karnataka SSP hosts. Removing a source-catalog or student-referenced scholarship archives it instead of deleting linked history.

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

The app initializes `instance/edubridge.sqlite3` and synchronizes `data/scholarships.json` on startup. Synchronization is idempotent: JSON records use a stable provider/name source key; an admin-managed database override is preserved across restarts. Student accounts, profiles, bookmarks, applications, and conversations are not deleted by catalog sync. The SQLite tracker, privacy-consent, and admin-catalog migrations preserve existing records; the admin migration adds only `admin_managed` and `catalog_source_key` columns plus a unique source-key index. Its rollback helper refuses to remove those fields while admin overrides exist.

Catalog entries keep application portals and information links separate. URLs must use HTTPS and an approved official NSP or Karnataka SSP host. Each record has source URLs, a source-check date, a verification flag, eligibility metadata, and a cycle deadline when one has been confirmed. Update catalog details only after checking current official notices. Missing or uncertain information should remain flagged; do not infer values or describe this small catalog as exhaustive.

### Official source automation

The fixed source registry supports NSP and the Karnataka SSP post-matric and pre-matric panels. SSP uses two source IDs because the portal reuses a few published data-scheme-id values between those panels. NSP does not expose a stable card ID; its connector uses a tagged deterministic identity based on the official specification path and normalized title, or a normalized title fallback. This derived identity is labeled as such and is not represented as a government-issued ID.

The existing JSON seed synchronization still runs during startup. Official website fetching is separate and never runs during Flask startup. Run an explicit preview or synchronization from the project folder:

~~~bash
flask --app app catalog-sync-dry-run --source all
flask --app app catalog-sync --source all
~~~

Select nsp, karnataka_ssp_postmatric, or karnataka_ssp_prematric to run one source. A real sync only writes source records, run history, and pending proposals. Review them in Admin Portal → Source review. Approval creates or updates a scholarship as inactive and unverified; new records also require an administrator to supply an official application URL checked on the provider portal. Then use the existing scholarship editor to verify details and activate the record. Rejected or absent source entries do not delete or deactivate catalog rows. Never copy department-wide SSP dates into scheme deadlines. Admin-entered application URLs are validated as links only and are never used as scraper targets.

Install the BeautifulSoup dependency with the existing environment:

~~~bash
python -m pip install -r requirements.txt
~~~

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
EDUBRIDGE_SKIP_DOTENV=1 DATABASE_URL=sqlite:// PYTHONWARNINGS=ignore python -m unittest discover -s tests -v
EDUBRIDGE_SKIP_DOTENV=1 DATABASE_URL=sqlite:// python -m compileall -q app.py config.py extensions.py models.py routes services tests
EDUBRIDGE_SKIP_DOTENV=1 DATABASE_URL=sqlite:// node --check static/js/app.js
EDUBRIDGE_SKIP_DOTENV=1 DATABASE_URL=sqlite:// node --check static/js/admin.js
node --check static/js/auth.js
EDUBRIDGE_SKIP_DOTENV=1 DATABASE_URL=sqlite:// flask --app app routes
```

The suite covers OAuth callback handling, email/password registration and login, password hashing, email verification and reset tokens, session invalidation, account suspension, auth CSRF/rate limiting, no-auto-link behavior, migration preservation/idempotency, profile validation, catalog sync and URL validation, scholarship filters, eligibility boundaries/missing rules, saved-record and tracker ownership, tracker migration, dashboard data, assistant context isolation/history/deletion/CSRF/rate limiting, safe provider failures, Gemini fallback behavior, admin allowlist enforcement, scholarship CRUD/CSRF, and admin schema migration. Gemini calls are mocked in tests.

## Security controls and known limitations

- Flask signed sessions use HTTP-only cookies and `SameSite=Lax`; configure a persistent random `SECRET_KEY`. Set `COOKIE_SECURE=true` when serving over HTTPS.
- Protected pages and write actions use authentication, ownership filters, and session CSRF tokens. Authenticated responses are marked `private, no-store`; basic browser security headers are set.
- ORM queries use parameterized SQL. Jinja escaping and JavaScript `textContent` protect user-visible text. Catalog URLs are allowlisted before sync.
- Chat has a per-account one-minute request limit and message size limit. It sends relevant student context to Google; this is not a local-only AI system.
- This project has no distributed rate limiter, external database, scheduled backups, centralized error monitoring, formal migration history, or independent penetration test. SQLite backups are operator-run with an integrity-checked manifest. The Admin Portal does not replace those deployment controls.
- The scheme catalog is small and manually maintained. Current provider notices, institution lists, available slots, document verification, and scholarship decisions require official confirmation.
- The app does not submit applications or contact providers. Settings persist AI data consent and provide account deletion; notification and dashboard display preferences are not implemented.
- Legacy `/workspace/<feature>` links redirect to the matching active page; unknown feature names return 404.

More implementation detail is in [the audit](docs/STAGE5_AUDIT.md), [security notes](docs/SECURITY.md), [testing guide](docs/TESTING.md), and the other files in `docs/`.
