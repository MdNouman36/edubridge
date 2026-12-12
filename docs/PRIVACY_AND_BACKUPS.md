# EduBridge Privacy, Retention and Backup Policy

Last reviewed: 26 November 2026
Status: Project operating policy. Deployment-specific controls must be
verified before this policy is presented as a production guarantee.

## 1. Student data

EduBridge stores account information, student profile details, saved
scholarships, application tracker records, assistant conversations and
technical assistant request timestamps.

Student records are associated with the signed-in EduBridge account.
Scholarship catalogue records are shared application data, not student data.
The Admin Portal records minimal administrative audit metadata: administrator
account ID and verified email, target account numeric ID, action, timestamp,
outcome, and allowlisted before/after values. It does not store target student
names, emails, profile contents, tracker notes, application references, or
assistant messages in those events.

## 2. AI assistant and consent

The AI assistant is optional. A student must explicitly accept the AI
privacy notice before sending assistant requests. Revoking consent blocks
future assistant requests.

Relevant message history, profile matching fields, education details and
selected scholarship or tracker summaries may be sent to Google Gemini,
depending on the question. Information already sent to Google cannot be
recalled by revoking consent.

Assistant conversations remain in the account until the student deletes
them or the account is deleted. Google's separate retention and processing
practices are governed by Google's applicable terms and settings.

## 3. Account deletion

A signed-in student can request account deletion from Settings by entering
DELETE and submitting the CSRF-protected form.

Deletion removes the EduBridge user record and its dependent profile,
saved scholarship, application tracker, assistant conversation and
assistant request-event records through configured database relationships.
It does not delete the student's Google account or shared scholarship
catalogue records. Administrative audit events are separate operational
records and are not deleted with student-owned rows. They retain the acting
administrator's email, numeric account IDs, and limited action details, not
the target student's identity fields or profile contents.

Deletion from the live database does not immediately remove copies in
existing backups. Those copies expire under the backup retention policy.

## 4. Retention schedule

- Student account records: retained while the account exists; deleted on
  successful account deletion.
- Assistant conversations: retained until individually deleted or the
  account is deleted.
- Assistant request events: records older than one day are cleaned up
  opportunistically when a new assistant request consumes quota.
- Database backups: rolling maximum retention target of 30 days.
- Administrative audit metadata: retained in the application database and
  its backups, including the administrator email snapshot needed to identify
  the actor. No automated expiry is configured until the college adopts an
  audit-log retention period.
- Scholarship catalogue: retained as shared application data and managed
  separately from student account deletion.

This schedule must be reviewed when legal, institutional or deployment
requirements are established. It does not claim that external providers
follow the same schedule.

## 5. Backup procedure

Before upgrades, migrations or important data changes:

1. Stop writes to the application or put it into maintenance mode.
2. Create a consistent SQLite backup using SQLite's backup API or another
   SQLite-supported online backup method. Do not copy a live database file
   while it may be writing.
3. Store backups outside the public web directory, restrict filesystem
   permissions to the application operator, and protect the host using
   full-disk encryption.
4. Keep no more than 30 days of rolling backups. Securely remove expired
   backup files.
5. Record the backup date and verify it using SQLite `PRAGMA quick_check`
   and `PRAGMA foreign_key_check`.

The backup utility records a restricted `backups/backup_manifest.json` only
after a backup passes both checks. The utility reads the configured SQLite
path without importing or starting the Flask application, so it does not run
application migrations or catalog synchronization before copying the database.

Example verification:

    sqlite3 backup-file.sqlite3 "PRAGMA quick_check;"
    sqlite3 backup-file.sqlite3 "PRAGMA foreign_key_check;"

Expected results: `ok` for quick_check and no rows for foreign_key_check.

## 6. Restore procedure

1. Stop the application and prevent database writes.
2. Preserve a separate copy of the current database before restoring.
3. Restore the selected backup to the configured SQLite database location.
4. Run `PRAGMA quick_check` and `PRAGMA foreign_key_check`.
5. Start the application and verify sign-in, profile, saved items, tracker
   and assistant conversation access.
6. Record the restore date, backup used and verification result.

A restore test must be performed against a temporary copy or isolated
environment first. Never test restoration by overwriting the only live
database.

## 7. Operational limitations

A written policy does not itself configure scheduled backups, encryption,
automated expiry, monitoring or restore testing. These controls must be
implemented and verified for each deployment before making production
assurances. Access to backups must be limited to authorized operators.
