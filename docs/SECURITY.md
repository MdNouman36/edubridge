# Security controls and remaining risks

## Controls present in the implementation

- **Authentication:** Google OAuth/OpenID Connect through Authlib; verified email required; local session is reset before writing the user ID after callback.
- **Session:** Flask signed cookies, HTTP-only, `SameSite=Lax`, seven-day permanent session lifetime. Secure-cookie mode is configurable with `COOKIE_SECURE`.
- **Authorization:** protected routes use a login decorator. Profile is reached through the current user; saved records, applications, and conversations include an owner filter.
- **CSRF:** session token validation protects profile, saved, tracker, logout, assistant message, and conversation-delete writes.
- **Input validation:** profile choice/range/length checks; tracker status/date/length checks; assistant JSON, non-empty message, message length, and account rate checks.
- **Database access:** SQLAlchemy ORM uses bound parameters; relevant unique/check constraints are in SQLite.
- **XSS:** Jinja autoescaping is used by default; assistant dynamic DOM values use `textContent`, not `innerHTML`.
- **Catalog links:** URL scheme and hostname are checked against an HTTPS allowlist at catalog sync. Model-generated URLs are stripped and links displayed by the assistant come from catalog rows.
- **Gemini errors:** browser responses are generic; terminal logging includes bounded exception/status metadata only, without raw exception text, prompt, response body, or API key.
- **Browser headers:** `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, and cross-domain policy header are set. Authenticated non-static responses are `private, no-store` and vary on Cookie.

## Configuration for a hosted environment

- Set a long, random, persistent `SECRET_KEY`; the generated fallback is for local use and changes across restarts.
- Serve only behind HTTPS and set `COOKIE_SECURE=true`.
- Keep OAuth and Gemini credentials in the server environment. Never expose `.env` through static serving, source control, logs, or screenshots.
- Use a production WSGI server, reverse-proxy HTTPS configuration, restrictive host configuration, backups, monitoring, and a managed database before public use.

## Remaining limitations

- There is no CSP because the current UI loads Google Fonts and does not yet define a nonce/hash strategy. Other response headers are present.
- The per-user rate limit is stored in SQLite and is not distributed/atomic across multiple application workers.
- Session cookies are signed rather than server-side; there is no session revocation store beyond clearing a browser session or rotating `SECRET_KEY`.
- No account deletion, profile data export, recovery workflow, formal retention policy, or independent penetration test exists.
- Gemini receives relevant profile comparison and scheme context for some prompts. Do not use the assistant with real sensitive student data without reviewing Google's current API data terms and completing institutional privacy review.
- The current SQLite migration only handles the tracker schema change. Future structural changes should use a migration framework with tested backups and rollback planning.

This document describes observed controls, not a production-readiness certification.
