# System architecture

## Component view

```mermaid
flowchart TD
    Browser[Student browser<br/>HTML, CSS, JavaScript]
    Flask[Flask app and blueprints]
    Auth[Authlib Google OIDC]
    Services[Eligibility, catalog, assistant-context and tracking services]
    Catalog[data/scholarships.json]
    DB[(SQLite via SQLAlchemy)]
    Gemini[Google Gemini API<br/>google-genai SDK]

    Browser -->|HTTPS in deployment / HTTP local| Flask
    Flask <--> Auth
    Flask --> Services
    Catalog -->|startup sync| DB
    Services <--> DB
    Services -->|selected bounded prompt context| Gemini
    Gemini -->|assistant text only| Services
    Services --> Flask
    Flask --> Browser
```

## Application structure

- `app.py` loads the project-root `.env`, configures Flask/SQLAlchemy/OAuth, registers blueprints, attaches response security headers, initializes tables, runs the existing SQLite tracker migration, and syncs the catalog.
- `routes/auth.py` handles login, Google authorization/callback, session creation, and CSRF-protected logout.
- `routes/main.py` renders the public landing page and account dashboard.
- `routes/workspace.py` handles profile editing, explorer filters, eligibility results, and legacy feature aliases that redirect to active pages.
- `routes/student_workflow.py` handles saved scholarships, details, tracker CRUD, and settings.
- `routes/assistant.py` handles authenticated, CSRF-protected chat and conversation deletion.
- `services/eligibility.py` is the deterministic profile-to-catalog rule comparator.
- `services/scholarship_service.py` validates trusted HTTPS URLs, synchronizes JSON records, and filters scholarships.
- `services/assistant_context.py` selects relevant account-scoped profile comparisons, catalog rows, saved items, tracker statuses, and bounded history.
- `services/assistant_service.py` initializes Gemini server-side, calls `generate_content`, retries provider deadline failures once with the configured low-latency fallback, sanitizes links from model text, and logs only safe provider metadata.

## Request and identity flow

1. A visitor follows `/auth/google`.
2. Authlib creates the OIDC authorization request using the configured callback `/auth/google/callback`.
3. The callback obtains validated user information and accepts only a verified email. The application finds or creates the local `User`, clears the old session, then stores the local user ID in a permanent signed session.
4. A `before_request` hook loads that user into `g.current_user`.
5. Protected routes use `login_required`; private SQL queries include `user_id` or ownership filters.
6. State-changing requests compare the submitted CSRF token against the token in the signed session.

## Eligibility flow

The eligibility page loads active scholarships from SQLite, applies `evaluate_scholarship` to each record, and groups results into likely matches, potential matches, and known conflicts. Hard conflicts take precedence. Missing data, unstructured rules, unverified records, dated guideline notes, and provider checks that cannot be established from the profile keep results provisional. A result never indicates approval.

## Assistant flow

The browser sends a bounded message with a CSRF header to Flask. The route checks authentication, ownership of any selected conversation, request quota, and message length. Context selection uses the authenticated `User` only. The service sends limited relevant context and recent chat messages to Gemini. Official application links are supplied separately from the catalog; URLs in generated prose are removed. Successful turns are stored under the current account. Errors return generic browser messages.

## Runtime and deployment boundary

The included command runs Flask's development server. The project has no reverse-proxy setup, external database, production WSGI service configuration, distributed rate limiter, backup system, or health monitoring. Those are deployment tasks, not capabilities of the current implementation.
