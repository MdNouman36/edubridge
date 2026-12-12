import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import create_app
from extensions import db
from models import AdminAuditEvent, Scholarship, ScholarshipApplication, SavedScholarship, StudentProfile, User
from services.admin_control_migration import migrate_admin_control_schema, require_verified_backup_if_needed
from services.admin_health import read_backup_status
from services.admin_analytics import collect_analytics
from sqlalchemy import create_engine, text


class EduBridgeAdminControlTests(unittest.TestCase):
    ADMIN_EMAIL = "control-admin@example.edu"

    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "admin-control-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
            "GEMINI_API_KEY": None,
            "GEMINI_MODEL": "gemini-test-model",
            "ADMIN_EMAILS": (self.ADMIN_EMAIL,),
        })
        self.context = self.app.app_context()
        self.context.push()
        self.admin = User(google_sub="control-admin", email=self.ADMIN_EMAIL, name="Control Admin")
        self.student = User(google_sub="control-student", email="student-control@example.edu", name="Mira Student")
        self.other_student = User(google_sub="control-student-2", email="another-student@example.edu", name="Asha Learner")
        db.session.add_all([self.admin, self.student, self.other_student])
        db.session.commit()
        self.admin_id = self.admin.id
        self.student_id = self.student.id
        self.admin_client = self.app.test_client()
        self.student_client = self.app.test_client()
        with self.admin_client.session_transaction() as session:
            session["user_id"] = self.admin_id
        with self.student_client.session_transaction() as session:
            session["user_id"] = self.student_id

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def csrf(self, client, path):
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        with client.session_transaction() as session:
            return session["csrf_token"]

    def test_admin_portal_has_independent_shell_and_students_are_denied_direct_routes(self):
        paths = (
            "/admin/", "/admin/users", "/admin/scholarships", "/admin/analytics",
            "/admin/activity", "/admin/security", "/admin/health",
        )
        for path in paths:
            with self.subTest(path=path):
                admin_response = self.admin_client.get(path)
                self.assertEqual(admin_response.status_code, 200)
                self.assertIn(b"ADMIN PORTAL", admin_response.data)
                self.assertIn(b"/static/css/admin.css", admin_response.data)
                self.assertNotIn(b"STUDENT PORTAL", admin_response.data)
                self.assertEqual(self.student_client.get(path).status_code, 403)
        anonymous = self.app.test_client().get("/admin/")
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn("/auth/login", anonymous.location)

    def test_user_search_pagination_and_detail_view_minimize_private_fields(self):
        profile = StudentProfile(
            user_id=self.student_id,
            education_level="Undergraduate",
            course="Computer Science",
            academic_year="2",
            institution="Example College",
            annual_family_income=123456,
            disability_status="No",
            category="Sensitive category",
        )
        db.session.add(profile)
        db.session.commit()

        response = self.admin_client.get("/admin/users?q=Mira&status=active")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Mira Student", response.data)
        self.assertNotIn(b"Asha Learner", response.data)
        self.assertNotIn(self.ADMIN_EMAIL.encode(), response.data)

        detail = self.admin_client.get(f"/admin/users/{self.student_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Computer Science", detail.data)
        self.assertNotIn(b"123456", detail.data)
        self.assertNotIn(b"Sensitive category", detail.data)
        self.assertNotIn(b"disability_status", detail.data)

        for index in range(30):
            db.session.add(User(
                google_sub=f"page-user-{index}",
                email=f"page-user-{index}@example.edu",
                name=f"Page User {index}",
            ))
        db.session.commit()
        first = self.admin_client.get("/admin/users")
        second = self.admin_client.get("/admin/users?page=2")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIn(b"Page 1 of 2", first.data)
        self.assertIn(b"Page 2 of 2", second.data)

    def test_suspension_is_guarded_audited_and_blocks_existing_student_and_admin_sessions(self):
        token = self.csrf(self.admin_client, f"/admin/users/{self.student_id}")
        rejected = self.admin_client.post(
            f"/admin/users/{self.student_id}/suspension",
            data={"suspended": "true"},
        )
        self.assertEqual(rejected.status_code, 302)
        self.assertFalse(self.student.is_suspended)
        self.assertEqual(AdminAuditEvent.query.filter_by(action="account.suspend").count(), 0)
        response = self.admin_client.post(
            f"/admin/users/{self.student_id}/suspension",
            data={"csrf_token": token, "suspended": "true"},
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(self.student)
        self.assertTrue(self.student.is_suspended)
        event = AdminAuditEvent.query.filter_by(action="account.suspend").one()
        self.assertEqual(event.actor_user_id, self.admin_id)
        self.assertEqual(event.actor_email, self.ADMIN_EMAIL)
        self.assertEqual(event.target_id, self.student_id)
        self.assertEqual(event.changes["fields"]["is_suspended"], {"before": False, "after": True})

        with self.student_client.session_transaction() as session:
            session["user_id"] = self.student_id
        protected_paths = ("/dashboard", "/workspace/profile", "/workspace/settings", "/workspace/assistant")
        for path in protected_paths:
            with self.subTest(path=path):
                with self.student_client.session_transaction() as session:
                    session["user_id"] = self.student_id
                result = self.student_client.get(path)
                self.assertEqual(result.status_code, 302)
                self.assertIn("/auth/login", result.location)
                with self.student_client.session_transaction() as session:
                    self.assertNotIn("user_id", session)

        self.admin.is_suspended = True
        db.session.commit()
        with self.admin_client.session_transaction() as session:
            session["user_id"] = self.admin_id
        denied = self.admin_client.get("/admin/")
        self.assertEqual(denied.status_code, 302)
        with self.admin_client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_admin_cannot_suspend_self_and_suspended_account_cannot_sign_in_again(self):
        token = self.csrf(self.admin_client, "/admin/users")
        response = self.admin_client.post(
            f"/admin/users/{self.admin_id}/suspension",
            data={"csrf_token": token, "suspended": "true"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.admin.is_suspended)

        self.student.is_suspended = True
        db.session.commit()
        userinfo = {
            "sub": self.student.google_sub,
            "email": self.student.email,
            "email_verified": True,
            "name": self.student.name,
        }
        with patch("routes.auth.oauth.google.authorize_access_token", return_value={"userinfo": userinfo}):
            response = self.app.test_client().get("/auth/google/callback")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.location)

    def test_successful_scholarship_change_and_audit_event_are_committed_together(self):
        scholarship = Scholarship.query.first()
        token = self.csrf(self.admin_client, "/admin/scholarships")
        response = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/status",
            data={"csrf_token": token, "active": "false"},
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(scholarship)
        self.assertFalse(scholarship.active)
        event = AdminAuditEvent.query.filter_by(action="scholarship.deactivate").one()
        self.assertEqual(event.target_id, scholarship.id)
        self.assertEqual(event.changes["fields"]["active"], {"before": True, "after": False})
        self.assertEqual(self.admin_client.get("/admin/activity").status_code, 200)
        self.assertEqual(self.student_client.get("/admin/activity").status_code, 403)

    def test_failed_commit_rolls_back_scholarship_change_and_audit_event_together(self):
        scholarship = Scholarship.query.first()
        token = self.csrf(self.admin_client, "/admin/scholarships")
        with patch("routes.admin.db.session.commit", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(RuntimeError):
                self.admin_client.post(
                    f"/admin/scholarships/{scholarship.id}/status",
                    data={"csrf_token": token, "active": "false"},
                )
        db.session.rollback()
        db.session.expire_all()
        self.assertTrue(db.session.get(Scholarship, scholarship.id).active)
        self.assertEqual(AdminAuditEvent.query.filter_by(action="scholarship.deactivate").count(), 0)

    def test_account_deletion_cascade_does_not_rewrite_operational_audit_records(self):
        target_id = self.student_id
        event = AdminAuditEvent(
            actor_user_id=self.admin_id,
            actor_email=self.ADMIN_EMAIL,
            action="account.suspend",
            target_type="user",
            target_id=target_id,
            changes={"fields": {"is_suspended": {"before": False, "after": True}}},
        )
        db.session.add(event)
        db.session.commit()
        event_id = event.id
        db.session.delete(self.student)
        db.session.commit()
        self.assertIsNone(db.session.get(User, target_id))
        retained = db.session.get(AdminAuditEvent, event_id)
        self.assertIsNotNone(retained)
        self.assertEqual(retained.target_id, target_id)
        self.assertEqual(retained.actor_email, self.ADMIN_EMAIL)

    def test_analytics_use_real_student_and_engagement_rows(self):
        now = datetime.now(timezone.utc)
        self.student.created_at = now - timedelta(days=2)
        scholarship = Scholarship.query.first()
        db.session.add(SavedScholarship(user_id=self.student_id, scholarship_id=scholarship.id, created_at=now - timedelta(days=1)))
        db.session.add(ScholarshipApplication(
            user_id=self.student_id,
            scholarship_id=scholarship.id,
            status="Preparing Documents",
            created_at=now - timedelta(days=1),
        ))
        db.session.commit()
        today = date.today()
        result = collect_analytics(today - timedelta(days=10), today)
        self.assertEqual(result["registered_students"], 2)
        self.assertEqual(result["registrations_in_period"], 2)
        self.assertEqual(result["saves_in_period"], 1)
        self.assertEqual(result["applications_in_period"], 1)
        self.assertEqual(result["application_status_counts"], {"Preparing Documents": 1})
        self.assertEqual(result["top_saved_scholarships"][0]["id"], scholarship.id)

    def test_health_page_hides_api_key_and_explicit_gemini_check_is_mocked(self):
        secret = "never-render-this-test-key"
        self.app.config["GEMINI_API_KEY"] = secret
        with patch("services.admin_health._backup_manifest_path", return_value=Path("/tmp/edubridge-test-manifest-missing.json")):
            page = self.admin_client.get("/admin/health")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(secret.encode(), page.data)
        self.assertIn(b"No verified manifest recorded", page.data)

        token = self.csrf(self.admin_client, "/admin/health")
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value.text = "OK"
        with patch("services.admin_health.genai.Client", return_value=mock_client):
            response = self.admin_client.post(
                "/admin/health/gemini-check", data={"csrf_token": token}, follow_redirects=True
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Gemini responded", response.data)
        request_args = mock_client.models.generate_content.call_args.kwargs
        self.assertEqual(request_args["contents"], "Respond with OK.")
        self.assertNotIn(secret.encode(), response.data)
        self.assertEqual(self.student_client.get("/admin/health").status_code, 403)

    def test_backup_manifest_validation_and_additive_suspension_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            backup = directory / "sample.sqlite3"
            backup.write_bytes(b"verified bytes")
            manifest = directory / "backup_manifest.json"
            manifest.write_text(json.dumps({
                "created_at_utc": "2026-11-28T00:00:00+00:00",
                "file": backup.name,
                "bytes": backup.stat().st_size,
                "quick_check": "ok",
                "foreign_key_errors": 0,
            }))
            self.assertEqual(read_backup_status(manifest)["status"], "verified")
            backup.unlink()
            self.assertEqual(read_backup_status(manifest)["status"], "unavailable")

        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            source = directory / "legacy.sqlite3"
            engine = create_engine(f"sqlite:///{source}")
            with engine.begin() as connection:
                connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(320) NOT NULL)"))
                connection.execute(text("INSERT INTO users (id, email) VALUES (1, 'existing@example.edu')"))
                connection.execute(text(
                    "CREATE TABLE admin_audit_events (id INTEGER PRIMARY KEY, actor_user_id INTEGER NOT NULL, action VARCHAR(100) NOT NULL)"
                ))
                connection.execute(text(
                    "INSERT INTO admin_audit_events (id, actor_user_id, action) VALUES (1, 1, 'legacy.event')"
                ))
            manifest = directory / "backup_manifest.json"
            with self.assertRaisesRegex(RuntimeError, "schema changes require a verified backup"):
                require_verified_backup_if_needed(engine, manifest)

            backup = directory / "legacy-verified.sqlite3"
            backup.write_bytes(b"backup file tracked by a verified manifest")
            manifest.write_text(json.dumps({
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "file": backup.name,
                "bytes": backup.stat().st_size,
                "quick_check": "ok",
                "foreign_key_errors": 0,
            }))
            self.assertTrue(require_verified_backup_if_needed(engine, manifest))
            self.assertTrue(migrate_admin_control_schema(engine))
            self.assertTrue(migrate_admin_control_schema(engine))
            with engine.connect() as connection:
                columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(users)")}
                record = connection.exec_driver_sql("SELECT id, email, is_suspended FROM users").one()
                audit_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(admin_audit_events)")}
                audit_actor = connection.exec_driver_sql("SELECT actor_user_id, action, actor_email FROM admin_audit_events").one()
            self.assertIn("is_suspended", columns)
            self.assertEqual(tuple(record), (1, "existing@example.edu", 0))
            self.assertIn("actor_email", audit_columns)
            self.assertEqual(tuple(audit_actor), (1, "legacy.event", ""))
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
