# Testing guide

## Automated test command

From the project folder with `.venv` active:

```bash
PYTHONWARNINGS=ignore python -m unittest discover -s tests -v
```

The suite uses isolated in-memory SQLite apps for route/service tests. Gemini SDK calls are mocked; tests do not need a live key and do not incur API charges.

Scholarship source connector tests use saved HTML fixtures and mocked HTTP responses; they do not fetch government pages. A separate live-source preview can be run explicitly:

~~~bash
flask --app app catalog-sync-dry-run --source all
~~~

That command records run history but does not create source records or proposals. The synchronization command queues parsed candidates for admin review.

## Additional checks

```bash
python -m compileall -q app.py config.py extensions.py models.py routes services tests
node --check static/js/app.js
node --check static/js/admin.js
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

- Official source fixtures, NSP student deadline versus verification-date parsing, SSP department/ID extraction without invented scheme URLs or deadlines, stable source identity, normalized hash change detection, repeated-candidate deduplication, invalid candidate rejection, safe HTTP failure logging, review approval/rejection, manual record protection, and audit/catalog transaction rollback.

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
- Admin email allowlist and fail-closed behavior, admin dashboard metrics/navigation, scholarship create/edit/status/delete safeguards, CSRF and input validation, source-sync override persistence, and additive migration preservation.
- Separate Admin Portal shell and route denial, user search/pagination and minimized profile details, suspension across existing student/admin sessions and OAuth callback, same-transaction admin audit events, real date-filtered analytics, health checks without credential exposure, and additive suspension migration preservation.

## Admin Dashboard v1 verification

Verified on 27 November 2026:

- Full unittest suite: 44 tests passed. Tests used in-memory SQLite and mocked external Gemini calls.
- Admin routes: registered and protected; non-admin and unauthenticated access checks passed.
- Python syntax: 27 Python files parsed successfully without writing bytecode to the project.
- JavaScript syntax: `node --check static/js/app.js` passed.
- The existing project SQLite file was not used by the automated tests. The admin migration was tested against a separate in-memory legacy schema and preserved its existing row.

## Manual smoke test

1. Start with `flask --app app run --debug --host 127.0.0.1`.
2. Sign in through Google using the configured callback URI.
3. Save a profile, open Explorer and Eligibility, and confirm current official notices from catalog links.
4. Save a scholarship, update its tracker status, then verify dashboard counts.
5. Send one assistant question and confirm its source cards point to catalog pages. Delete the conversation and confirm it disappears.
6. Sign out and confirm protected pages return to login.

Manual smoke tests require working Google OAuth and Gemini credentials. Automated tests intentionally do not use those live services.
