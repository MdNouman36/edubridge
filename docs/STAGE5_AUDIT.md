# Stage 5 implementation audit

Audit date: 14 November 2026

Scope reviewed: Flask startup/configuration, Google OAuth, route protection and ownership filters, SQLAlchemy models and SQLite initialization/migration, scholarship JSON and sync/eligibility services, assistant request/context handling, templates, CSS/JavaScript, requirements, tests, and README.

The fixes listed below have been implemented. The final suite and runtime smoke-check results are recorded in `TESTING.md` after verification.

## Findings

| Severity | Finding | Evidence | Resolution |
| --- | --- | --- | --- |
| High | The eligibility engine could label a student “Likely eligible” even when catalogued `additional_checks` or a current-notice verification warning still needed provider confirmation. It also treated a scholarship with no structured rules as a match if no field happened to conflict. | `services/eligibility.py` previously based the final status only on hard conflicts and missing profile fields. | **Fixed:** unresolved scheme checks, unverified records, dated/current-notice notes, and missing structured rules now remain “Potential match”. |
| Medium | The saved marks/CGPA and age fields were not compared against explicitly supplied rule thresholds. Course terms were checked by unrestricted substring, which could create a false positive. | `services/eligibility.py`; `StudentProfile` stores age and marks/CGPA. | **Fixed:** explicit age, percentage, and CGPA rules use inclusive boundaries; course matching uses word/phrase boundaries. Boundary tests added. No threshold is inferred from merit selection. |
| Medium | OAuth callback failures used `logger.exception`, which can include provider exception text and stack details in the terminal. | `routes/auth.py` callback exception handler. | **Fixed:** logs only the exception class and returns the existing generic browser message. Gemini logging records bounded status metadata only. |
| Medium | Private pages did not set explicit no-store cache headers, and the app did not set basic browser security headers. | `app.py` had no response security-header hook. | **Fixed:** set conservative security headers and mark authenticated non-static responses `private, no-store`. |
| Medium | Keyboard and screen-reader affordances were incomplete: no skip link, no current-page/expanded state on navigation, and focus indication relied on individual controls. Many compact workspace helper labels were below 10px. | `templates/base.html`, `templates/landing.html`, `templates/login.html`, `static/css/style.css`, `static/js/app.js`. | **Fixed:** added skip navigation, menu state and Escape handling, current-page/landmark labels, visible focus, associated profile errors, and larger minimum workspace text. Existing reduced-motion support remains. |
| Medium | The Top Class College benefit text omitted the guideline’s separate higher ceiling for specified private flying-club commercial-pilot training. | `data/scholarships.json` benefit summary vs. linked official scheme guideline. | **Fixed:** catalog states the ₹3.72 lakh exception for the specified training route and retains the ₹2 lakh general private-institution cap. |
| Low | The project has no versioned migration framework. Legacy feature links also needed to resolve to actual destinations instead of showing an inert preview. | `routes/workspace.py`, `services/application_migration.py`. | **Fixed:** known legacy aliases now redirect to active feature pages and unknown aliases return 404. The existing SQLite migration limitation is documented; do not claim deployment-grade migrations. |

## Scholarship source review

The catalog contains five named central schemes and one Karnataka SSP directory record; it is not exhaustive. The 2026–27 National Scholarship Portal listing supports the 30 November 2026 application deadline shown for the listed current-cycle schemes. Linked AICTE guidelines are dated 2020–21; the PM-YASASVI Top Class College guideline is amended from 2023–24. Therefore, amounts and rule details are presented with those versions and require confirmation against current notices. The SSP directory remains `information_verified: false`, has no fixed award or deadline, and points to the official Karnataka portal.

Primary references reviewed:

- [NSP 2026–27 listings](https://scholarships.gov.in/ciolt/All-Scholarships)
- [AICTE Pragati degree guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2010_G.pdf)
- [AICTE Pragati diploma guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2011_G.pdf)
- [AICTE Saksham degree guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2012_G.pdf)
- [AICTE Saksham diploma guideline](https://scholarships.gov.in/public/schemeGuidelines/AICTE/AICTE_2013_G.pdf)
- [PM-YASASVI Top Class College guideline](https://scholarships.gov.in/public/schemeGuidelines/ApprovedmodifieddraftofTopClassCollege.pdf)
- [Karnataka SSP](https://ssp.postmatric.karnataka.gov.in)

## Controls confirmed

- OAuth uses Authlib’s authorization-code flow and accepts only a verified Google email. The callback is `/auth/google/callback`.
- Protected routes use a login decorator. Profile, saved records, tracker entries, and conversations are queried with the signed-in user ID. Assistant deletion also checks conversation ownership.
- State-changing forms and JSON chat requests check the session CSRF token; the chat endpoint limits message size and per-account request frequency.
- ORM queries are parameterized. Jinja autoescaping is enabled by default, and assistant DOM content is written with `textContent`.
- Catalog URLs are checked against an HTTPS allowlist before sync. Gemini context contains selected catalog/profile comparison details and account-scoped saved/tracker statuses; tracker notes and application references are not sent.
- Gemini SDK errors return generic browser text and terminal logging avoids exception messages, response bodies, prompts, and secrets.
- SQLite initialization is idempotent and the tracker migration preserves existing IDs, owners, notes, dates, and statuses. Catalog synchronization updates scholarship rows by provider/name and does not delete student records.

## Remaining limitations

- This is a local academic project, not a production deployment. There is no external database, distributed rate limiter, backup/restore process, operational monitoring, formal migration history, or security review by an independent assessor.
- `SECRET_KEY` must be set to a persistent random value and `COOKIE_SECURE=true` when deployed over HTTPS. Development server/debug commands must not be used as a public deployment server.
- Gemini sends each selected turn’s bounded context to Google’s API. Students should review Google’s data terms before entering sensitive information.
- The scholarship catalog is small, not exhaustive, and depends on manual source review. Provider notices, deadlines, institute lists, and allocations can change.
- Eligibility is a deterministic comparison of the rules represented in the catalog; it cannot validate documents, marksheets, domicile, institution approval, available slots, or official decisions.
- Settings currently expose account/privacy information and shortcuts only; no preferences are persisted.
- Known legacy feature links redirect to active pages; unknown aliases return 404.
