import re
import unittest
from datetime import date, timedelta

from sqlalchemy import create_engine, inspect, text

from app import create_app
from extensions import db
from models import (
    APPLICATION_STATUSES,
    SavedScholarship,
    Scholarship,
    ScholarshipApplication,
    User,
)
from services.application_migration import migrate_application_tracker_schema


class EduBridgeStageThreeTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "stage-three-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()
        self.user = User(google_sub="stage3-user-one", email="stage3-one@example.edu", name="Asha Student")
        self.other_user = User(google_sub="stage3-user-two", email="stage3-two@example.edu", name="Ravi Student")
        db.session.add_all([self.user, self.other_user])
        db.session.commit()
        self.user_id = self.user.id
        self.other_user_id = self.other_user.id
        self.scholarship = Scholarship.query.order_by(Scholarship.id).first()
        with self.client.session_transaction() as session:
            session["user_id"] = self.user_id
        self.other_client = self.app.test_client()
        with self.other_client.session_transaction() as session:
            session["user_id"] = self.other_user_id

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def csrf(self, client, page="/workspace/tracker"):
        response = client.get(page)
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def test_saved_scholarships_save_unsave_and_account_isolation(self):
        token = self.csrf(self.client, "/workspace/explorer")
        response = self.client.post(
            f"/workspace/saved/{self.scholarship.id}/save",
            data={"csrf_token": token, "return_to": "explorer"},
        )
        self.assertEqual(response.status_code, 302)
        saved = SavedScholarship.query.filter_by(user_id=self.user_id).one()
        self.assertEqual(saved.scholarship_id, self.scholarship.id)
        self.assertIsNone(SavedScholarship.query.filter_by(user_id=self.other_user_id).first())

        detail = self.client.get(f"/workspace/scholarships/{self.scholarship.id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Saved", detail.data)
        self.assertIn(b"Open official application portal", detail.data)

        other_saved_page = self.other_client.get("/workspace/saved")
        self.assertEqual(other_saved_page.status_code, 200)
        self.assertIn(b"No saved scholarships yet", other_saved_page.data)
        self.assertNotIn(self.scholarship.name.encode(), other_saved_page.data)

        remove_token = self.csrf(self.client, "/workspace/saved")
        self.client.post(
            f"/workspace/saved/{self.scholarship.id}/remove",
            data={"csrf_token": remove_token},
        )
        self.assertIsNone(SavedScholarship.query.filter_by(user_id=self.user_id).first())

        detail_token = self.csrf(self.client, f"/workspace/scholarships/{self.scholarship.id}")
        from_detail = self.client.post(
            f"/workspace/saved/{self.scholarship.id}/save",
            data={"csrf_token": detail_token},
        )
        self.assertEqual(from_detail.location, f"/workspace/scholarships/{self.scholarship.id}")
        explorer_token = self.csrf(self.client, "/workspace/explorer")
        from_explorer = self.client.post(
            f"/workspace/saved/{self.scholarship.id}/remove",
            data={"csrf_token": explorer_token, "return_to": "explorer"},
        )
        self.assertEqual(from_explorer.location, "/workspace/explorer")
        self.assertIsNone(SavedScholarship.query.filter_by(user_id=self.user_id).first())

    def test_saved_actions_require_csrf_and_are_idempotent(self):
        invalid = self.client.post(f"/workspace/saved/{self.scholarship.id}/save", data={})
        self.assertEqual(invalid.status_code, 302)
        self.assertEqual(SavedScholarship.query.count(), 0)

        token = self.csrf(self.client, "/workspace/explorer")
        for _ in range(2):
            self.client.post(f"/workspace/saved/{self.scholarship.id}/save", data={"csrf_token": token})
        self.assertEqual(SavedScholarship.query.filter_by(user_id=self.user_id).count(), 1)

    def test_tracker_crud_validation_and_valid_status_updates(self):
        deadline = date.today() + timedelta(days=12)
        token = self.csrf(self.client)
        created = self.client.post("/workspace/tracker", data={
            "csrf_token": token,
            "scholarship_id": str(self.scholarship.id),
            "deadline": deadline.isoformat(),
            "notes": "Collect income certificate",
            "application_reference": "LOCAL-REF-001",
        })
        self.assertEqual(created.status_code, 302)
        record = ScholarshipApplication.query.filter_by(user_id=self.user_id).one()
        self.assertEqual(record.status, "Not Started")
        self.assertEqual(record.deadline, deadline)
        self.assertEqual(record.notes, "Collect income certificate")
        self.assertEqual(record.application_reference, "LOCAL-REF-001")

        token = self.csrf(self.client)
        preparing = self.client.post(f"/workspace/tracker/{record.id}", data={
            "csrf_token": token,
            "status": "Preparing Documents",
            "deadline": deadline.isoformat(),
            "submission_date": "",
            "notes": "Documents gathered",
            "application_reference": "LOCAL-REF-002",
        })
        self.assertEqual(preparing.status_code, 302)
        db.session.refresh(record)
        self.assertEqual(record.status, "Preparing Documents")
        self.assertEqual(record.notes, "Documents gathered")

        token = self.csrf(self.client)
        submitted = self.client.post(f"/workspace/tracker/{record.id}", data={
            "csrf_token": token,
            "status": "Submitted",
            "deadline": deadline.isoformat(),
            "submission_date": date.today().isoformat(),
            "notes": "Submitted externally by student; tracked here",
            "application_reference": "PORTAL-123",
        })
        self.assertEqual(submitted.status_code, 302)
        db.session.refresh(record)
        self.assertEqual(record.status, "Submitted")
        self.assertEqual(record.submission_date, date.today())
        self.assertEqual(record.application_reference, "PORTAL-123")

        invalid_date = self.client.post(f"/workspace/tracker/{record.id}", data={
            "csrf_token": token,
            "status": "Not Started",
            "deadline": "not-a-date",
            "submission_date": "",
        })
        self.assertEqual(invalid_date.status_code, 302)
        db.session.refresh(record)
        self.assertEqual(record.status, "Submitted")

        token = self.csrf(self.client)
        invalid_status = self.client.post(f"/workspace/tracker/{record.id}", data={
            "csrf_token": token,
            "status": "Applied",
            "deadline": deadline.isoformat(),
        })
        self.assertEqual(invalid_status.status_code, 302)
        db.session.refresh(record)
        self.assertEqual(record.status, "Submitted")

        tracker_page = self.client.get("/workspace/tracker")
        self.assertIn(b"never submits applications to providers", tracker_page.data)
        self.assertIn(b"PORTAL-123", tracker_page.data)
        self.assertEqual(len(APPLICATION_STATUSES), 7)

        token = self.csrf(self.client)
        deleted = self.client.post(f"/workspace/tracker/{record.id}/delete", data={"csrf_token": token})
        self.assertEqual(deleted.status_code, 302)
        self.assertIsNone(ScholarshipApplication.query.filter_by(id=record.id).first())

    def test_tracker_records_are_private_and_owner_checks_cover_edits_and_deletes(self):
        record = ScholarshipApplication(
            user_id=self.user_id,
            scholarship_id=self.scholarship.id,
            status="Not Started",
        )
        db.session.add(record)
        db.session.commit()
        application_id = record.id
        other_token = self.csrf(self.other_client)
        response = self.other_client.post(f"/workspace/tracker/{application_id}", data={
            "csrf_token": other_token,
            "status": "Approved",
        })
        self.assertEqual(response.status_code, 404)
        response = self.other_client.post(f"/workspace/tracker/{application_id}/delete", data={
            "csrf_token": other_token,
        })
        self.assertEqual(response.status_code, 404)
        db.session.refresh(record)
        self.assertEqual(record.status, "Not Started")

        other_tracker = self.other_client.get("/workspace/tracker")
        self.assertIn(b"Tracked scholarships <span>0</span>", other_tracker.data)

    def test_dashboard_includes_saved_progress_recent_records_and_deadlines(self):
        saved_scholarship = self.scholarship
        overdue_scholarship = Scholarship.query.filter(Scholarship.id != saved_scholarship.id).first()
        upcoming_scholarship = Scholarship.query.filter(
            Scholarship.id.notin_([saved_scholarship.id, overdue_scholarship.id])
        ).first()
        db.session.add(SavedScholarship(user_id=self.user_id, scholarship_id=saved_scholarship.id))
        db.session.add_all([
            ScholarshipApplication(
                user_id=self.user_id,
                scholarship_id=overdue_scholarship.id,
                status="Preparing Documents",
                deadline=date.today() - timedelta(days=2),
            ),
            ScholarshipApplication(
                user_id=self.user_id,
                scholarship_id=upcoming_scholarship.id,
                status="Ready to Apply",
                deadline=date.today() + timedelta(days=5),
            ),
        ])
        db.session.commit()

        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Saved scholarships", response.data)
        self.assertIn(b"APPLICATION PROGRESS", response.data)
        self.assertIn(saved_scholarship.name.encode(), response.data)
        self.assertIn(upcoming_scholarship.name.encode(), response.data)
        self.assertIn(b"1 active tracker deadline", response.data)
        self.assertIn(b"/workspace/settings", response.data)

    def test_settings_page_shows_account_privacy_and_csrf_logout_without_secrets(self):
        response = self.client.get("/workspace/settings")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"stage3-one@example.edu", response.data)
        self.assertIn(b"private to your EduBridge account", response.data)
        self.assertIn(b"Sign out", response.data)
        self.assertNotIn(b"GOOGLE_CLIENT_SECRET", response.data)

    def test_legacy_sqlite_tracker_migration_preserves_data_and_maps_statuses(self):
        engine = create_engine("sqlite://")
        raw = engine.raw_connection()
        cursor = raw.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        cursor.execute("CREATE TABLE scholarships (id INTEGER PRIMARY KEY)")
        cursor.execute("INSERT INTO users (id) VALUES (1)")
        for identifier in range(1, 7):
            cursor.execute("INSERT INTO scholarships (id) VALUES (?)", (identifier,))
        cursor.execute("""CREATE TABLE scholarship_applications (
            id INTEGER NOT NULL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            scholarship_id INTEGER NOT NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'Interested',
            notes TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            CONSTRAINT uq_application_user_scholarship UNIQUE (user_id, scholarship_id),
            CONSTRAINT ck_application_status CHECK (status IN ('Interested', 'Preparing documents', 'Applied', 'Under review', 'Awarded', 'Rejected')),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(scholarship_id) REFERENCES scholarships(id) ON DELETE CASCADE
        )""")
        legacy = [
            ("Interested", "Interested notes"),
            ("Preparing documents", "Prep notes"),
            ("Applied", "Applied notes"),
            ("Under review", "Review notes"),
            ("Awarded", "Award notes"),
            ("Rejected", "Rejection notes"),
        ]
        for identifier, (status, notes) in enumerate(legacy, start=1):
            cursor.execute(
                "INSERT INTO scholarship_applications VALUES (?, 1, ?, ?, ?, ?, ?)",
                (identifier, identifier, status, notes, "2026-11-01 00:00:00", "2026-11-02 00:00:00"),
            )
        raw.commit()
        cursor.close()
        raw.close()

        self.assertTrue(migrate_application_tracker_schema(engine))
        self.assertFalse(migrate_application_tracker_schema(engine))
        with engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("scholarship_applications")}
            rows = connection.execute(text(
                "SELECT id, user_id, scholarship_id, status, notes, submission_date, deadline, application_reference "
                "FROM scholarship_applications ORDER BY id"
            )).all()
        self.assertTrue({"submission_date", "deadline", "application_reference"}.issubset(columns))
        self.assertEqual([row.status for row in rows], [
            "Not Started", "Preparing Documents", "Submitted", "Under Review", "Approved", "Rejected",
        ])
        self.assertEqual(rows[2].notes, "Applied notes")
        self.assertEqual((rows[2].user_id, rows[2].scholarship_id), (1, 3))
        self.assertTrue(all(row.submission_date is None and row.deadline is None and row.application_reference is None for row in rows))
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
