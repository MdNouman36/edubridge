# Database design

EduBridge uses SQLite and Flask-SQLAlchemy. `db.create_all()` creates missing tables when the app starts. Focused SQLite migrations preserve existing records and add tracker, privacy-consent, admin-catalog, and account-suspension fields without rebuilding existing tables. The Admin Control Center migration is additive and idempotent; it has no destructive rollback. There is no general versioned migration history yet.

## Tables and relationships

| Table / model | Important fields | Relationship and constraints |
| --- | --- | --- |
| `users` / `User` | `id`, `google_sub`, `email`, `name`, `picture_url`, created/last-login times, AI consent fields, `is_suspended` | Unique Google subject and email. Owns one profile, saves, applications, conversations, and request events. Suspension blocks authenticated routes without changing ownership relationships. |
| `student_profiles` / `StudentProfile` | `user_id`, age, gender, state, district, education, course, year, institution, marks/CGPA, income, category, disability, updated time | One profile per user (`user_id` unique); delete cascades from user. |
| `scholarships` / `Scholarship` | name, provider, description, benefits, official and information URLs, JSON criteria/documents/levels/states/categories, type, income limit, deadline, verification flag, source-check date, active flag, `admin_managed`, nullable unique `catalog_source_key` | Shared catalog records; provider/name identify JSON records and the stable source key preserves admin overrides if their names/providers are edited. A unique SQLite index enforces source-key uniqueness. No student PII is stored here. |
| `saved_scholarships` / `SavedScholarship` | `user_id`, `scholarship_id`, created time | Unique user/scholarship pair; both foreign keys cascade on deletion. |
| `scholarship_applications` / `ScholarshipApplication` | user/scholarship IDs, status, notes, submission date, deadline, application reference, timestamps | Unique user/scholarship pair and status check constraint. Rows are owner-scoped in routes. |
| `assistant_conversations` / `AssistantConversation` | `user_id`, title, timestamps | Each conversation belongs to a user; deleting a user cascades to messages. |
| `assistant_messages` / `AssistantMessage` | conversation ID, role, content, source JSON, created time | Role constraint (`user` or `assistant`); messages cascade with conversation. Conversation access is owner-checked before reading or deleting. |
| `assistant_request_events` / `AssistantRequestEvent` | `user_id`, requested timestamp | Timestamp-only quota records, indexed by user/time; no chat text or API key. |
| `admin_audit_events` / `AdminAuditEvent` | actor user ID/email snapshot, action, target type/ID, outcome, sanitized changes JSON, timestamp | Deliberately has no user foreign key, so account cascades do not erase operational audit events. It stores no target student name/email or profile fields. |
| `catalog_sync_state` / `CatalogSyncState` | last attempt/success timestamps, status, record count, exception class | One status row records the latest startup catalog sync; it is not a historical event stream. |

## Official scholarship source automation

Official-source automation adds three tables without changing existing scholarship or student ownership relationships:

- **scholarship_source_records** stores the fixed source ID, published or explicitly derived external identity, optional scholarship link, official listing/specification/FAQ URLs, normalized content hash, observed source facts, and first/last seen and checked timestamps. A unique source-ID/external-ID pair prevents repeated imports.
- **catalog_sync_runs** records each explicit dry-run or sync attempt, counts, timestamps, HTTP status, and safe error category. Response bodies and credentials are not stored.
- **scholarship_change_proposals** stores a normalized candidate, content hash, proposed diff, duplicate candidates, pending/approved/rejected status, and reviewer metadata. Proposals do not appear in student discovery. Admin approval/rejection and its audit event are committed in the same transaction. Approved records remain inactive and unverified until an administrator verifies and activates them through the existing workflow.

## Data lifecycle

- Profiles, saved rows, tracker rows, conversations, messages, and quota events are private to a local user account.
- Deleting a user cascades through owned rows. Settings provides account deletion and conversation deletion. Minimal administrative audit rows are separate, retain numeric account IDs and limited status changes, and are covered by the privacy/retention policy.
- Catalog rows are loaded from `data/scholarships.json` on startup. Admin-managed rows are treated as database overrides and are not overwritten by sync. Admin removal archives imported or student-referenced rows; only unreferenced admin-created rows are hard-deleted.
- The tracker migration uses a transaction, copies IDs and ownership, maps prior status names, and checks foreign-key integrity before commit.

## Privacy considerations

The profile includes sensitive academic and financial attributes. It is stored locally in SQLite and not rendered publicly. The assistant includes only selected relevant fields in a Gemini request. Students should not enter real student data until they are comfortable with the provider's current data terms and the host's security practices.
