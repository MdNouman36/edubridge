# Testing guide

## Automated test command

From the project folder with `.venv` active:

```bash
PYTHONWARNINGS=ignore python -m unittest discover -s tests -v
```

The suite uses isolated in-memory SQLite apps for route/service tests. Gemini SDK calls are mocked; tests do not need a live key and do not incur API charges.

## Additional checks

```bash
python -m compileall -q app.py config.py extensions.py models.py routes services tests
node --check static/js/app.js
flask --app app routes
```

## Stage 5 verification result

Verified on 14 November 2026:

- `unittest`: 32 tests passed.
- Python compilation: passed.
- `flask --app app routes`: passed; all registered routes listed.
- `node --check static/js/app.js`: passed.
- Local startup smoke check on loopback: `/` returned 200, `/auth/login` returned 200, and unauthenticated `/dashboard` returned 302 to login.
- Documentation local-link check: 9 Markdown files checked, no broken local links.
- Gemini API key and Google OAuth secret were present in the root `.env` and neither exact value was found in templates or static assets. Secret values were not printed.

## Test coverage

- Google account renewal and verified email callback behavior.
- Authentication requirement on protected pages and safe callback errors.
- Profile create/edit, choice validation, numeric bounds, and CSRF rejection.
- Catalog count, idempotent synchronization, source dates, URL allowlisting, and incomplete-source rejection.
- Explorer search and education/state/category/type/income/deadline filters.
- Eligibility income and age boundaries, marks percentage and CGPA boundaries, education/category/state/gender conflicts, course phrase matching, missing inputs, unstructured criteria, and provisional outcomes.
- Saved scholarship create/remove, CSRF, idempotency, and account isolation.
- Application tracker CRUD, status validation, date validation, ownership isolation, and legacy SQLite migration preservation.
- Dashboard totals, recent records, and deadline summaries.
- Assistant authentication, context isolation, history storage/deletion, CSRF, request limits, privacy boundaries, mocked Gemini SDK request handling, timeout fallback, and safe errors.
- Security response headers, no-store behavior for authenticated pages, and safe OAuth error logging.

## Manual smoke test

1. Start with `flask --app app run --debug --host 127.0.0.1`.
2. Sign in through Google using the configured callback URI.
3. Save a profile, open Explorer and Eligibility, and confirm current official notices from catalog links.
4. Save a scholarship, update its tracker status, then verify dashboard counts.
5. Send one assistant question and confirm its source cards point to catalog pages. Delete the conversation and confirm it disappears.
6. Sign out and confirm protected pages return to login.

Manual smoke tests require working Google OAuth and Gemini credentials. Automated tests intentionally do not use those live services.
