# Database design

EduBridge uses SQLite and Flask-SQLAlchemy. `db.create_all()` creates missing tables when the app starts. A focused transactional migration updates the earlier tracker table while preserving existing records. There is no general versioned migration history yet.

## Tables and relationships

| Table / model | Important fields | Relationship and constraints |
| --- | --- | --- |
| `users` / `User` | `id`, `google_sub`, `email`, `name`, `picture_url`, created/last-login times | Unique Google subject and email. Owns one profile, saves, applications, conversations, and request events. |
| `student_profiles` / `StudentProfile` | `user_id`, age, gender, state, district, education, course, year, institution, marks/CGPA, income, category, disability, updated time | One profile per user (`user_id` unique); delete cascades from user. |
| `scholarships` / `Scholarship` | name, provider, description, benefits, official and information URLs, JSON criteria/documents/levels/states/categories, type, income limit, deadline, verification flag, source-check date, active flag | Shared catalog records; provider/name are the sync identity in service code. No student PII is stored here. |
| `saved_scholarships` / `SavedScholarship` | `user_id`, `scholarship_id`, created time | Unique user/scholarship pair; both foreign keys cascade on deletion. |
| `scholarship_applications` / `ScholarshipApplication` | user/scholarship IDs, status, notes, submission date, deadline, application reference, timestamps | Unique user/scholarship pair and status check constraint. Rows are owner-scoped in routes. |
| `assistant_conversations` / `AssistantConversation` | `user_id`, title, timestamps | Each conversation belongs to a user; deleting a user cascades to messages. |
| `assistant_messages` / `AssistantMessage` | conversation ID, role, content, source JSON, created time | Role constraint (`user` or `assistant`); messages cascade with conversation. Conversation access is owner-checked before reading or deleting. |
| `assistant_request_events` / `AssistantRequestEvent` | `user_id`, requested timestamp | Timestamp-only quota records, indexed by user/time; no chat text or API key. |

## Data lifecycle

- Profiles, saved rows, tracker rows, conversations, messages, and quota events are private to a local user account.
- Deleting a user cascades through owned rows. The UI currently provides conversation deletion, but not account deletion.
- Catalog rows are loaded from `data/scholarships.json` and updated by `(provider, name)` on startup. Catalog sync does not delete user accounts or user workflow data.
- The tracker migration uses a transaction, copies IDs and ownership, maps prior status names, and checks foreign-key integrity before commit.

## Privacy considerations

The profile includes sensitive academic and financial attributes. It is stored locally in SQLite and not rendered publicly. The assistant includes only selected relevant fields in a Gemini request. Students should not enter real student data until they are comfortable with the provider's current data terms and the host's security practices.
