# EduBridge project overview

## Problem statement

Students often have to search across government and state portals, compare scheme-specific rules, remember deadlines, and track application steps in separate places. EduBridge organizes a limited set of official-source opportunities and makes profile-based comparisons easier to review.

## Objectives

- Keep a student profile private and editable.
- Make a small, source-referenced scholarship catalog searchable.
- Explain which catalogued profile rules match, conflict, or still need confirmation.
- Let a student save opportunities and privately track application preparation.
- Provide a Gemini assistant that answers from selected EduBridge catalog/profile context and links back to catalog sources.

## Proposed system

EduBridge is a server-rendered Flask application using SQLite through Flask-SQLAlchemy. Students sign in with Google OpenID Connect. The platform compares profile fields with structured scholarship rules in `data/scholarships.json`, synchronizes those records into SQLite, and stores private profile, saved-scholarship, tracker, and assistant-conversation data.

## Implemented features

- Public landing page and Google sign-in pages.
- Protected dashboard, profile, explorer, eligibility, detail, saved, tracker, settings, and assistant pages.
- CSRF validation for profile, bookmark, tracker, logout, assistant message, and conversation deletion actions.
- Server-side validation for profile/tracker input and ownership-scoped records.
- Eligibility matching for catalogued category, gender, income, education, state, course terms, entry year, disability, and explicit age/percentage/CGPA thresholds.
- Gemini context retrieval from the current student's profile comparison, selected catalog records, saved items, tracker statuses, and bounded conversation history when relevant.

## Existing system limitations addressed

EduBridge combines information and workflow that otherwise require manual portal searches and personal reminders. It is not a replacement for official portals. The scholarship catalog is intentionally small and manually maintained; provider notices and decisions remain authoritative.

## Technology stack

- Python 3 and Flask
- Flask-SQLAlchemy and SQLite
- HTML templates with Jinja, CSS, and vanilla JavaScript
- Authlib for Google OAuth/OpenID Connect
- Google `google-genai` SDK for Gemini API calls
- `python-dotenv` for local environment configuration
- Python `unittest` with in-memory SQLite and mocked provider responses

## Limitations and future enhancements

- Add more schemes only after checking their official source and current-cycle notification.
- Add a versioned migration system and operational backups before a hosted deployment.
- Add a distributed rate limiter and monitoring if the app is deployed to multiple workers.
- Consider explicit user-controlled data export/deletion and configurable AI data-sharing consent.
- Add institution, sibling, gap-year, competing-award, and other eligibility fields only when supported by a real scheme and appropriate privacy design.
- Persistent Settings preferences are not implemented. Legacy feature aliases redirect to active pages, and unknown aliases return 404.
