import json
import unittest

from app import create_app
from extensions import db
from models import SavedScholarship, Scholarship, ScholarshipApplication, User
from services.admin_auth import is_admin_user
from services.admin_migration import (
    migrate_admin_scholarship_schema,
    rollback_admin_scholarship_schema,
)
from services.scholarship_service import sync_catalog
from sqlalchemy import create_engine, text


class EduBridgeAdminTests(unittest.TestCase):
    ADMIN_EMAIL = "catalog-admin@example.edu"

    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "admin-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
            "ADMIN_EMAILS": (self.ADMIN_EMAIL,),
        })
        self.context = self.app.app_context()
        self.context.push()
        self.admin = User(
            google_sub="admin-test-user",
            email=self.ADMIN_EMAIL,
            name="Catalog Admin",
        )
        self.student = User(
            google_sub="student-test-user",
            email="student@example.edu",
            name="Student User",
        )
        db.session.add_all([self.admin, self.student])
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

    def csrf(self, client=None, path="/admin/scholarships"):
        client = client or self.admin_client
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        with client.session_transaction() as session:
            self.assertIn("csrf_token", session)
            return session["csrf_token"]

    def scholarship_form(self, token, **overrides):
        values = {
            "csrf_token": token,
            "name": "College AI Support Award",
            "provider": "Example Government Department",
            "description": "A verified support opportunity for eligible students.",
            "benefits": "See official notice",
            "official_url": "https://scholarships.gov.in/Students",
            "information_url": "https://scholarships.gov.in/Students",
            "eligibility_criteria": '{"max_family_income": 300000, "education_levels": ["Undergraduate"]}',
            "required_documents": '["Income certificate"]',
            "education_levels": '["Undergraduate"]',
            "states": '["Karnataka"]',
            "categories": '["OBC"]',
            "scholarship_type": "Need-based",
            "income_limit": "300000",
            "deadline": "2026-12-15",
            "source_checked_at": "2026-11-27",
            "information_verified": "on",
            "active": "on",
        }
        values.update(overrides)
        return values

    def test_only_allowlisted_signed_in_accounts_can_access_admin_routes(self):
        self.assertTrue(is_admin_user(self.admin, (self.ADMIN_EMAIL.upper(),)))
        self.assertFalse(is_admin_user(self.admin, ()))
        self.app.config["ADMIN_EMAILS"] = ()
        self.assertEqual(self.admin_client.get("/admin").status_code, 403)
        self.app.config["ADMIN_EMAILS"] = (self.ADMIN_EMAIL,)

        for path in (
            "/admin", "/admin/scholarships", "/admin/scholarships/new",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.student_client.get(path).status_code, 403)

        scholarship = Scholarship.query.first()
        self.assertEqual(
            self.student_client.get(f"/admin/scholarships/{scholarship.id}/edit").status_code,
            403,
        )
        self.assertEqual(
            self.student_client.post(
                f"/admin/scholarships/{scholarship.id}/edit",
                data={"csrf_token": "forged"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.student_client.post(f"/admin/scholarships/{scholarship.id}/status").status_code,
            403,
        )
        self.assertEqual(
            self.student_client.post(f"/admin/scholarships/{scholarship.id}/delete").status_code,
            403,
        )
        self.assertEqual(
            self.student_client.post("/admin/scholarships/new").status_code,
            403,
        )
        dashboard = self.student_client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn(b"Admin dashboard", dashboard.data)

        anonymous = self.app.test_client().get("/admin")
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn("/auth/login", anonymous.location)

    def test_admin_dashboard_uses_database_counts_and_admin_navigation(self):
        response = self.admin_client.get("/admin")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Registered non-admin accounts", response.data)
        self.assertIn(b"SCHOLARSHIP RECORDS", response.data)
        self.assertIn(b"Recently added scholarships", response.data)
        self.assertIn(b"Admin dashboard", response.data)
        self.assertNotIn(self.student.email.encode(), response.data)
        self.assertNotIn(self.admin.email.encode(), response.data)
        self.assertIn(b">1</strong>", response.data)
        self.assertIn(b">6</strong>", response.data)
        self.assertEqual(Scholarship.query.count(), 6)

    def test_admin_catalog_search_filters_and_displays_confirmed_removal(self):
        response = self.admin_client.get("/admin/scholarships?q=AICTE&status=active")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"AICTE Pragati", response.data)
        self.assertNotIn(b"PM-YASASVI", response.data)
        self.assertIn(b"data-confirm=", response.data)

        unverified = self.admin_client.get("/admin/scholarships?verified=unverified")
        self.assertEqual(unverified.status_code, 200)
        self.assertIn(b"Karnataka SSP", unverified.data)
        self.assertNotIn(b"AICTE Pragati", unverified.data)

    def test_create_edit_and_status_updates_validate_csrf_and_inputs(self):
        token = self.csrf(self.admin_client, "/admin/scholarships/new")
        invalid_csrf = self.admin_client.post(
            "/admin/scholarships/new", data=self.scholarship_form("invalid")
        )
        self.assertEqual(invalid_csrf.status_code, 400)
        self.assertIsNone(Scholarship.query.filter_by(name="College AI Support Award").first())

        invalid_url = self.admin_client.post(
            "/admin/scholarships/new",
            data=self.scholarship_form(token, official_url="https://unapproved.example/apply"),
        )
        self.assertEqual(invalid_url.status_code, 400)
        self.assertIn(b"approved official scholarship portal", invalid_url.data)

        invalid_json = self.admin_client.post(
            "/admin/scholarships/new",
            data=self.scholarship_form(token, eligibility_criteria="not-json"),
        )
        self.assertEqual(invalid_json.status_code, 400)
        inconsistent_rules = self.admin_client.post(
            "/admin/scholarships/new",
            data=self.scholarship_form(
                token,
                eligibility_criteria='{"max_family_income": 250000, "education_levels": ["Undergraduate"], "states": ["Kerala"]}',
            ),
        )
        self.assertEqual(inconsistent_rules.status_code, 400)
        self.assertIn(b"must match the corresponding discovery filter", inconsistent_rules.data)
        self.assertIsNone(Scholarship.query.filter_by(name="College AI Support Award").first())

        created = self.admin_client.post(
            "/admin/scholarships/new", data=self.scholarship_form(token)
        )
        self.assertEqual(created.status_code, 302)
        scholarship = Scholarship.query.filter_by(name="College AI Support Award").one()
        self.assertTrue(scholarship.admin_managed)
        self.assertIsNone(scholarship.catalog_source_key)
        self.assertEqual(scholarship.eligibility_criteria["max_family_income"], 300000)
        self.assertIn(b"College AI Support Award", self.student_client.get("/workspace/explorer").data)

        token = self.csrf(self.admin_client, f"/admin/scholarships/{scholarship.id}/edit")
        edited = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/edit",
            data=self.scholarship_form(token, benefits="Updated official benefit summary"),
        )
        self.assertEqual(edited.status_code, 302)
        db.session.refresh(scholarship)
        self.assertEqual(scholarship.benefits, "Updated official benefit summary")

        no_csrf = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/status", data={"active": "false"}
        )
        self.assertEqual(no_csrf.status_code, 302)
        db.session.refresh(scholarship)
        self.assertTrue(scholarship.active)

        token = self.csrf(self.admin_client)
        deactivated = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/status",
            data={"csrf_token": token, "active": "false"},
        )
        self.assertEqual(deactivated.status_code, 302)
        db.session.refresh(scholarship)
        self.assertFalse(scholarship.active)
        self.assertNotIn(b"College AI Support Award", self.student_client.get("/workspace/explorer").data)

        token = self.csrf(self.admin_client)
        activated = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/status",
            data={"csrf_token": token, "active": "true"},
        )
        self.assertEqual(activated.status_code, 302)
        db.session.refresh(scholarship)
        self.assertTrue(scholarship.active)
        self.assertIn(b"College AI Support Award", self.student_client.get("/workspace/explorer").data)

    def test_catalog_seed_overrides_survive_sync_and_referenced_records_archive(self):
        scholarship = Scholarship.query.order_by(Scholarship.id).first()
        self.assertTrue(scholarship.catalog_source_key)
        token = self.csrf(self.admin_client, f"/admin/scholarships/{scholarship.id}/edit")
        values = self.scholarship_form(
            token,
            name=scholarship.name,
            provider=scholarship.provider,
            description=scholarship.description,
            benefits="Admin-reviewed catalog override",
            official_url=scholarship.official_url,
            information_url=scholarship.information_url,
            eligibility_criteria=json.dumps(scholarship.eligibility_criteria),
            required_documents=json.dumps(scholarship.required_documents),
            education_levels=json.dumps(scholarship.education_levels),
            states=json.dumps(scholarship.states),
            categories=json.dumps(scholarship.categories),
            scholarship_type=scholarship.scholarship_type or "",
            income_limit=str(scholarship.income_limit or ""),
            deadline=scholarship.deadline.isoformat() if scholarship.deadline else "",
            source_checked_at=scholarship.source_checked_at.isoformat() if scholarship.source_checked_at else "2026-11-27",
        )
        response = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/edit", data=values
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(scholarship)
        self.assertTrue(scholarship.admin_managed)
        stable_key = scholarship.catalog_source_key
        sync_catalog()
        db.session.refresh(scholarship)
        self.assertEqual(scholarship.benefits, "Admin-reviewed catalog override")
        self.assertEqual(scholarship.catalog_source_key, stable_key)

        db.session.add(SavedScholarship(user_id=self.student_id, scholarship_id=scholarship.id))
        db.session.add(ScholarshipApplication(user_id=self.student_id, scholarship_id=scholarship.id))
        db.session.commit()
        token = self.csrf(self.admin_client)
        removed = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/delete",
            data={"csrf_token": token},
        )
        self.assertEqual(removed.status_code, 302)
        db.session.refresh(scholarship)
        self.assertFalse(scholarship.active)
        self.assertTrue(scholarship.admin_managed)
        self.assertEqual(SavedScholarship.query.filter_by(scholarship_id=scholarship.id).count(), 1)
        self.assertEqual(ScholarshipApplication.query.filter_by(scholarship_id=scholarship.id).count(), 1)
        self.assertEqual(
            self.student_client.get(f"/workspace/scholarships/{scholarship.id}").status_code,
            200,
        )
        sync_catalog()
        db.session.refresh(scholarship)
        self.assertFalse(scholarship.active)

    def test_unreferenced_admin_added_scholarship_can_be_deleted(self):
        token = self.csrf(self.admin_client, "/admin/scholarships/new")
        self.admin_client.post("/admin/scholarships/new", data=self.scholarship_form(token))
        scholarship = Scholarship.query.filter_by(name="College AI Support Award").one()
        token = self.csrf(self.admin_client)
        response = self.admin_client.post(
            f"/admin/scholarships/{scholarship.id}/delete",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(db.session.get(Scholarship, scholarship.id))

    def test_student_explorer_remains_unchanged_and_active_catalog_is_visible(self):
        response = self.student_client.get("/workspace/explorer")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"AICTE Pragati", response.data)
        self.assertNotIn(b"Admin dashboard", response.data)

    def test_admin_schema_migration_is_additive_idempotent_and_preserves_rows(self):
        engine = create_engine("sqlite://")
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE scholarships (id INTEGER PRIMARY KEY, name VARCHAR(240) NOT NULL)"
            ))
            connection.execute(text("INSERT INTO scholarships (id, name) VALUES (1, 'Existing record')"))

        self.assertTrue(migrate_admin_scholarship_schema(engine))
        self.assertTrue(migrate_admin_scholarship_schema(engine))
        with engine.connect() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(scholarships)")}
            record = connection.execute(text("SELECT id, name, admin_managed, catalog_source_key FROM scholarships")).one()
        self.assertTrue({"admin_managed", "catalog_source_key"}.issubset(columns))
        self.assertEqual(tuple(record), (1, "Existing record", 0, None))

        self.assertTrue(rollback_admin_scholarship_schema(engine))
        with engine.connect() as connection:
            rolled_back_columns = {
                row[1] for row in connection.exec_driver_sql("PRAGMA table_info(scholarships)")
            }
            self.assertEqual(
                tuple(connection.execute(text("SELECT id, name FROM scholarships")).one()),
                (1, "Existing record"),
            )
        self.assertNotIn("admin_managed", rolled_back_columns)
        self.assertNotIn("catalog_source_key", rolled_back_columns)

        migrate_admin_scholarship_schema(engine)
        with engine.begin() as connection:
            connection.execute(text("UPDATE scholarships SET admin_managed = 1 WHERE id = 1"))
        with self.assertRaisesRegex(RuntimeError, "admin-managed records exist"):
            rollback_admin_scholarship_schema(engine)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
