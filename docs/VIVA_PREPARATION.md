# Viva preparation

## One-minute project summary

EduBridge is a Flask and SQLite student scholarship-support platform. Students sign in through Google, maintain a private profile, search a small official-source catalog, review deterministic eligibility comparisons, save schemes, track their own application steps, and ask a Gemini assistant questions grounded in selected catalog/profile context. The platform provides guidance only; scholarship providers make final decisions.

## Likely questions and answers

### What problem does EduBridge solve?

It puts discovery, profile comparison, bookmarking, and application progress in one student workspace while preserving links to official portals and showing where information still needs confirmation.

### Why Flask and SQLite?

They fit a small academic project, make the request flow and data model understandable, and allow local demonstration without operating a separate database service. A hosted multi-user deployment should use a managed database and operational controls.

### How is login implemented?

Authlib handles Google's OpenID Connect authorization flow. The callback accepts a verified email, maps the Google subject to a local `User`, clears the session before setting the local user ID, and redirects to the dashboard.

### How does the eligibility checker work?

`services/eligibility.py` compares profile values to structured criteria in the catalog. A known mismatch produces “Criteria not met”; missing or unstructured rules and unresolved provider checks produce “Potential match”; matching structured rules produce “Likely eligible”. Income limits are inclusive at the boundary. It does not decide awards.

### Why does EduBridge not use Gemini to decide eligibility?

Eligibility must be deterministic and explainable. Gemini is used for natural-language explanations and guidance based on selected catalog/profile comparison context. It does not replace the rule engine or provider decision.

### How are official URLs protected from hallucination?

Official and information URLs are stored in the catalog, constrained to approved HTTPS hosts during sync, and returned separately from generated assistant text. The service removes URLs from model output; UI source cards link to catalog records.

### How are user records isolated?

Private routes query profiles through the current user and filter saved scholarships, tracker entries, and conversations by the signed-in user's ID. Conversation deletion also filters by owner. Tests exercise cross-account isolation.

### What protects state-changing requests?

Forms and assistant JSON posts include a per-session CSRF token. The assistant route also validates message type/length and applies a per-user request limit.

### What happens when Gemini times out?

The configured model is attempted first. On HTTP 504 or `DEADLINE_EXCEEDED`, the service retries once with `gemini-3.5-flash-lite`. If the retry fails, the browser receives a generic error; logs contain only bounded status metadata.

### What are the current limitations?

The catalog is small and manually updated. The rule engine cannot verify documents, institutional approval, allocations, or provider decisions. There is no distributed rate limiter, production server configuration, general migration history, monitoring, or independent penetration test. Preferences are not persisted.

### How was the project tested?

Python `unittest` uses isolated in-memory SQLite apps and mocked Gemini responses. The suite covers routes, ownership, profile and tracker input, source validation, eligibility boundaries, assistant context/privacy, fallback, and errors; compilation, Flask routes, and JavaScript syntax are checked separately.

## Short closing statement

EduBridge demonstrates a complete student workflow using real account isolation, a source-referenced scholarship catalog, transparent deterministic comparisons, and a server-side AI integration. It is a working academic prototype, not a replacement for official scholarship decisions or a certified production service.
