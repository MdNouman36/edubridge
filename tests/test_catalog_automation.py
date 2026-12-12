from pathlib import Path
import unittest
from unittest.mock import patch

import requests
from bs4 import BeautifulSoup
from sqlalchemy import create_engine

from app import create_app
from extensions import db
from models import (
    AdminAuditEvent,
    CatalogSyncRun,
    Scholarship,
    ScholarshipChangeProposal,
    ScholarshipSourceRecord,
    User,
)
from services.catalog_automation import run_catalog_sync
from services.catalog_automation_migration import migrate_catalog_automation_schema
from services.catalog_connectors import parse_source_html


FIXTURE_DIR = Path(__file__).parent / "fixtures" / "catalog"
ADMIN_EMAIL = "catalog-reviewer@example.edu"


def sample_candidate(**overrides):
    candidate = {
        "source_id": "nsp",
        "external_scheme_id": "spec:/public/schemeGuidelines/example.pdf|title:example-award",
        "identity_kind": "official_spec_path_and_title",
        "name": "Example Scholarship Award",
        "provider": "Example Department",
        "source_url": "https://scholarships.gov.in/All-Scholarships",
        "specification_url": "https://scholarships.gov.in/public/schemeGuidelines/example.pdf",
        "faq_url": "https://scholarships.gov.in/public/FAQ/example.pdf",
        "official_url": None,
        "application_window": {
            "scheme_open_from": "2026-06-01",
            "student_deadline": "2026-12-31",
            "student_deadline_state": "open_till",
            "student_deadline_qualifier": None,
            "student_deadline_raw": None,
        },
        "verification_windows": [
            {"label": "Institute Verification", "state": "Open till", "date": "2027-01-15"},
        ],
        "parse_warnings": [],
    }
    candidate.update(overrides)
    return candidate


class CatalogConnectorFixtureTests(unittest.TestCase):
    def test_nsp_fixture_separates_student_deadline_from_verification_dates(self):
        html = (FIXTURE_DIR / "nsp.html").read_text(encoding="utf-8")
        candidates = parse_source_html("nsp", html)
        self.assertEqual(len(candidates), 4)

        first = candidates[0]
        self.assertEqual(first["provider"], "Ministry of Home Affairs")
        self.assertEqual(first["application_window"]["student_deadline"], "2026-12-31")
        self.assertEqual(first["application_window"]["scheme_open_from"], "2026-06-01")
        self.assertEqual(
            first["verification_windows"],
            [
                {
                    "label": "Defective Application Verification",
                    "state": "Open till",
                    "date": "2027-01-15",
                },
                {
                    "label": "Institute Verification",
                    "state": "Open till",
                    "date": "2027-01-15",
                },
            ],
        )
        self.assertTrue(first["specification_url"].endswith("/example.pdf"))
        self.assertTrue(first["faq_url"].endswith("/example.pdf"))
        self.assertIsNone(first["official_url"])

        closed = candidates[1]
        self.assertEqual(closed["application_window"]["student_deadline"], "2026-11-30")
        self.assertEqual(closed["application_window"]["student_deadline_state"], "closed_on")

        invalid = candidates[2]
        self.assertIsNone(invalid["application_window"]["student_deadline"])
        self.assertEqual(invalid["application_window"]["student_deadline_raw"], "not-a-date")
        self.assertEqual(invalid["parse_warnings"], ["invalid_student_deadline"])
        renewal = candidates[3]
        self.assertEqual(renewal["application_window"]["student_deadline"], "2026-12-31")
        self.assertEqual(
            renewal["application_window"]["student_deadline_qualifier"],
            "for Renewal",
        )

    def test_ssp_fixture_uses_published_ids_and_never_assigns_department_dates(self):
        html = (FIXTURE_DIR / "ssp.html").read_text(encoding="utf-8")
        post = parse_source_html("karnataka_ssp_postmatric", html)
        pre = parse_source_html("karnataka_ssp_prematric", html)

        self.assertEqual(post[0]["external_scheme_id"], "354")
        self.assertEqual(post[0]["provider"], "Social Welfare Department")
        self.assertIsNone(post[0]["application_window"]["student_deadline"])
        self.assertIsNone(post[0]["official_url"])
        self.assertIsNone(post[0]["specification_url"])

        # The official ID 135 is reused for different programs in the two
        # panels. Distinct fixed source IDs preserve identity without inventing
        # or modifying the published external scheme ID.
        self.assertEqual(post[1]["external_scheme_id"], pre[0]["external_scheme_id"])
        self.assertNotEqual(post[1]["source_id"], pre[0]["source_id"])
        self.assertEqual(pre[0]["provider"], "Department of Disability Welfare")


class CatalogAutomationRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "PROPAGATE_EXCEPTIONS": False,
            "SECRET_KEY": "catalog-automation-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
            "ADMIN_EMAILS": (ADMIN_EMAIL,),
        })
        self.context = self.app.app_context()
        self.context.push()
        self.admin = User(
            google_sub="catalog-reviewer-google-id",
            email=ADMIN_EMAIL,
            name="Catalog Reviewer",
        )
        self.student = User(
            google_sub="catalog-review-student-id",
            email="student-catalog@example.edu",
            name="Student",
        )
        db.session.add_all([self.admin, self.student])
        db.session.commit()
        self.baseline_scholarship_count = Scholarship.query.count()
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

    def sync_candidates(self, candidates):
        with patch("services.catalog_automation.fetch_source_candidates", return_value=(candidates, 200)):
            return run_catalog_sync("nsp")

    def test_unchanged_changed_and_duplicate_candidates_create_review_proposals_only(self):
        candidate = sample_candidate()
        result = self.sync_candidates([candidate, candidate])
        self.assertEqual(result["new_count"], 1)
        self.assertEqual(result["duplicate_count"], 1)
        self.assertEqual(result["proposal_count"], 1)
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)
        self.assertEqual(ScholarshipSourceRecord.query.count(), 1)
        self.assertEqual(ScholarshipChangeProposal.query.count(), 1)

        unchanged = self.sync_candidates([candidate])
        self.assertEqual(unchanged["unchanged_count"], 1)
        self.assertEqual(unchanged["proposal_count"], 0)
        self.assertEqual(ScholarshipChangeProposal.query.count(), 1)

        changed_candidate = sample_candidate(
            application_window={
                "scheme_open_from": "2026-06-01",
                "student_deadline": "2027-01-10",
                "student_deadline_state": "open_till",
                "student_deadline_qualifier": None,
                "student_deadline_raw": None,
            }
        )
        changed = self.sync_candidates([changed_candidate])
        self.assertEqual(changed["changed_count"], 1)
        self.assertEqual(changed["proposal_count"], 1)
        self.assertEqual(ScholarshipChangeProposal.query.count(), 2)
        # A scraper run never publishes or edits scholarship rows.
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)

    def test_dry_run_records_history_without_creating_source_rows_or_proposals(self):
        with patch(
            "services.catalog_automation.fetch_source_candidates",
            return_value=([sample_candidate()], 200),
        ):
            result = self.app.test_cli_runner().invoke(
                args=["catalog-sync-dry-run", "--source", "nsp"]
            )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("dry-run", result.output)
        self.assertEqual(CatalogSyncRun.query.count(), 1)
        self.assertEqual(ScholarshipSourceRecord.query.count(), 0)
        self.assertEqual(ScholarshipChangeProposal.query.count(), 0)

        with patch(
            "services.catalog_automation.fetch_source_candidates",
            return_value=([sample_candidate()], 200),
        ):
            sync_result = self.app.test_cli_runner().invoke(
                args=["catalog-sync", "--source", "nsp"]
            )
        self.assertEqual(sync_result.exit_code, 0, sync_result.output)
        self.assertIn("(sync)", sync_result.output)
        self.assertEqual(CatalogSyncRun.query.count(), 2)
        self.assertEqual(ScholarshipSourceRecord.query.count(), 1)
        self.assertEqual(ScholarshipChangeProposal.query.count(), 1)
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)

    def test_invalid_or_missing_candidate_values_are_not_proposed(self):
        invalid_name = sample_candidate(name="")
        invalid_host = sample_candidate(
            external_scheme_id="bad-link",
            specification_url="https://unrelated.example/apply",
        )
        userinfo_url = sample_candidate(
            external_scheme_id="userinfo-link",
            official_url="https://user@scholarships.gov.in/apply",
        )
        result = self.sync_candidates([invalid_name, invalid_host, userinfo_url])
        self.assertEqual(result["invalid_count"], 3)
        self.assertEqual(result["proposal_count"], 0)
        self.assertEqual(ScholarshipSourceRecord.query.count(), 0)

    def test_failed_http_request_is_recorded_without_response_body(self):
        with patch(
            "services.catalog_connectors.requests.get",
            side_effect=requests.Timeout("request timed out with private details"),
        ):
            result = run_catalog_sync("nsp")
        self.assertEqual(result["status"], "failure")
        run = db.session.get(CatalogSyncRun, result["run_id"])
        self.assertEqual(run.status, "failure")
        self.assertEqual(run.error_code, "Timeout")
        self.assertNotIn("private details", run.error_code)
        self.assertEqual(ScholarshipSourceRecord.query.count(), 0)

    def test_admin_approval_creates_inactive_unverified_record_and_audit_atomically(self):
        result = self.sync_candidates([sample_candidate()])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        token = self.csrf(
            self.admin_client,
            f"/admin/catalog-review/{proposal.id}",
        )
        invalid_link = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={
                "csrf_token": token,
                "official_url": "https://unrelated.example/apply",
                "confirm_official_url": "on",
            },
        )
        self.assertEqual(invalid_link.status_code, 302)
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, proposal.id).status,
            "pending",
        )
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)

        with patch(
            "routes.admin.record_admin_event",
            side_effect=RuntimeError("forced audit failure"),
        ):
            failed = self.admin_client.post(
                f"/admin/catalog-review/{proposal.id}/approve",
                data={
                    "csrf_token": token,
                    "official_url": "https://scholarships.gov.in/ApplicationForm/",
                    "confirm_official_url": "on",
                },
            )
        self.assertEqual(failed.status_code, 500)
        db.session.expire_all()
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)
        self.assertEqual(db.session.get(ScholarshipChangeProposal, proposal.id).status, "pending")

        token = self.csrf(
            self.admin_client,
            f"/admin/catalog-review/{proposal.id}",
        )
        approved = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={
                "csrf_token": token,
                "official_url": "https://scholarships.gov.in/ApplicationForm/",
                "confirm_official_url": "on",
            },
        )
        self.assertEqual(approved.status_code, 302)
        scholarship = Scholarship.query.filter_by(name="Example Scholarship Award").one()
        self.assertFalse(scholarship.active)
        self.assertFalse(scholarship.information_verified)
        self.assertEqual(scholarship.deadline.isoformat(), "2026-12-31")
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, proposal.id).status,
            "approved",
        )
        self.assertEqual(AdminAuditEvent.query.filter_by(action="catalog.proposal.approve").count(), 1)
        self.assertEqual(AdminAuditEvent.query.filter_by(action="scholarship.source_review.approve").count(), 1)

    def test_proposal_review_uses_structured_source_sections_and_collapsed_technical_data(self):
        candidate = sample_candidate(
            parse_warnings=["invalid_student_deadline"],
            application_window={
                "scheme_open_from": "2026-06-01",
                "student_deadline": None,
                "student_deadline_state": None,
                "student_deadline_qualifier": None,
                "student_deadline_raw": "not-a-date",
            },
        )
        self.sync_candidates([candidate])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        response = self.admin_client.get(f"/admin/catalog-review/{proposal.id}")
        self.assertEqual(response.status_code, 200)

        page = BeautifulSoup(response.data, "html.parser")
        self.assertIn("Department / provider", page.get_text(" "))
        self.assertIn("National Scholarship Portal", page.get_text(" "))
        self.assertIn("Source identity", page.get_text(" "))
        self.assertIn("Identity method", page.get_text(" "))
        self.assertIn("Source last checked", page.get_text(" "))
        self.assertIn("Student application deadline", page.get_text(" "))
        self.assertIn("Institution and department verification windows", page.get_text(" "))
        self.assertIn("Source data needs a manual check", page.get_text(" "))

        link_map = {link.get_text(" ", strip=True): link.get("href") for link in page.select(".ap-source-link-card a")}
        self.assertEqual(
            link_map["Open source listing ↗"],
            "https://scholarships.gov.in/All-Scholarships",
        )
        self.assertTrue(link_map["Open official specification ↗"].endswith("example.pdf"))
        self.assertTrue(link_map["Open official FAQ ↗"].endswith("example.pdf"))

        technical = page.select_one("details.ap-review-technical-details")
        self.assertIsNotNone(technical)
        self.assertIsNone(technical.get("open"))
        self.assertTrue(all(pre.find_parent("details") == technical for pre in page.find_all("pre")))
        application_input = page.select_one('input[name="official_url"]')
        self.assertIsNotNone(application_input)
        self.assertEqual(application_input.get("value", ""), "")
        self.assertIn("listing, FAQ, and specification links are not application URLs", page.get_text(" "))

    def test_validated_candidate_application_url_prefills_but_requires_confirmation(self):
        application_url = "https://scholarships.gov.in/ApplicationForm/example"
        self.sync_candidates([sample_candidate(official_url=application_url)])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        response = self.admin_client.get(f"/admin/catalog-review/{proposal.id}")
        page = BeautifulSoup(response.data, "html.parser")
        application_input = page.select_one('input[name="official_url"]')
        self.assertEqual(application_input.get("value"), application_url)
        self.assertIn("confirm_official_url", {item.get("name") for item in page.select("input")})

        token = self.csrf(self.admin_client, f"/admin/catalog-review/{proposal.id}")
        response = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={"csrf_token": token, "official_url": application_url},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.session.get(ScholarshipChangeProposal, proposal.id).status, "pending")
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)

    def test_validated_linked_scholarship_url_is_shown_as_read_only(self):
        self.sync_candidates([sample_candidate()])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        source_record = db.session.get(ScholarshipSourceRecord, proposal.source_record_id)
        application_url = "https://scholarships.gov.in/ApplicationForm/existing"
        scholarship = Scholarship(
            name="Example Scholarship Award",
            provider="Example Department",
            description="Existing linked scholarship.",
            official_url=application_url,
            information_url="https://scholarships.gov.in/public/schemeGuidelines/example.pdf",
            eligibility_criteria={},
            required_documents=[],
            education_levels=[],
            states=[],
            categories=[],
            active=False,
            information_verified=False,
        )
        db.session.add(scholarship)
        db.session.flush()
        proposal.scholarship_id = scholarship.id
        source_record.scholarship_id = scholarship.id
        db.session.commit()

        response = self.admin_client.get(f"/admin/catalog-review/{proposal.id}")
        self.assertEqual(response.status_code, 200)
        page = BeautifulSoup(response.data, "html.parser")
        existing_url = page.select_one(".ap-existing-url-field input[readonly]")
        self.assertIsNotNone(existing_url)
        self.assertEqual(existing_url.get("value"), application_url)
        self.assertTrue(
            page.select_one(f'.ap-application-url-existing a[href="{application_url}"]')
        )

    def test_missing_application_url_or_confirmation_leaves_proposal_pending(self):
        self.sync_candidates([sample_candidate()])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        token = self.csrf(self.admin_client, f"/admin/catalog-review/{proposal.id}")

        missing_url = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={"csrf_token": token, "official_url": "", "confirm_official_url": "on"},
        )
        self.assertEqual(missing_url.status_code, 302)
        self.assertEqual(db.session.get(ScholarshipChangeProposal, proposal.id).status, "pending")

        missing_confirmation = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={
                "csrf_token": token,
                "official_url": "https://scholarships.gov.in/ApplicationForm/example",
            },
        )
        self.assertEqual(missing_confirmation.status_code, 302)
        self.assertEqual(db.session.get(ScholarshipChangeProposal, proposal.id).status, "pending")
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)
        self.assertEqual(AdminAuditEvent.query.filter_by(action="catalog.proposal.approve").count(), 0)

    def test_rejection_is_audited_and_student_cannot_access_review_routes(self):
        self.sync_candidates([sample_candidate()])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        admin_page = self.admin_client.get("/admin/catalog-review")
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn(b"Source review", admin_page.data)
        self.assertEqual(
            self.student_client.get("/admin/catalog-review").status_code,
            403,
        )
        bad_csrf = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/reject",
            data={"csrf_token": "invalid"},
        )
        self.assertEqual(bad_csrf.status_code, 302)
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, proposal.id).status,
            "pending",
        )
        self.assertEqual(AdminAuditEvent.query.filter_by(action="catalog.proposal.reject").count(), 0)
        token = self.csrf(
            self.admin_client,
            f"/admin/catalog-review/{proposal.id}",
        )
        response = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/reject",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, proposal.id).status,
            "rejected",
        )
        self.assertEqual(AdminAuditEvent.query.filter_by(action="catalog.proposal.reject").count(), 1)
        self.assertEqual(Scholarship.query.count(), self.baseline_scholarship_count)

    def test_cross_source_duplicate_is_linked_for_review_instead_of_duplicated(self):
        self.sync_candidates([sample_candidate()])
        first = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        ssp_candidate = sample_candidate(
            source_id="karnataka_ssp_postmatric",
            external_scheme_id="354",
            identity_kind="official_data_scheme_id",
            source_url="https://ssp.karnataka.gov.in/",
            specification_url=None,
            faq_url=None,
            application_window={
                "scheme_open_from": None,
                "student_deadline": None,
                "student_deadline_state": None,
                "student_deadline_qualifier": None,
                "student_deadline_raw": None,
            },
            verification_windows=[],
        )
        with patch(
            "services.catalog_automation.fetch_source_candidates",
            return_value=([ssp_candidate], 200),
        ):
            result = run_catalog_sync("karnataka_ssp_postmatric")
        self.assertEqual(result["new_count"], 1)
        second = ScholarshipChangeProposal.query.filter(
            ScholarshipChangeProposal.status == "pending",
            ScholarshipChangeProposal.id != first.id,
        ).one()
        self.assertEqual(second.duplicate_proposal_ids, [first.id])

        token = self.csrf(self.admin_client, f"/admin/catalog-review/{first.id}")
        response = self.admin_client.post(
            f"/admin/catalog-review/{first.id}/approve",
            data={
                "csrf_token": token,
                "official_url": "https://scholarships.gov.in/ApplicationForm/",
                "confirm_official_url": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        linked_scholarship = Scholarship.query.filter_by(name="Example Scholarship Award").one()

        token = self.csrf(self.admin_client, f"/admin/catalog-review/{second.id}")
        response = self.admin_client.post(
            f"/admin/catalog-review/{second.id}/approve",
            data={
                "csrf_token": token,
                "scholarship_id": str(linked_scholarship.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Scholarship.query.count(),
            self.baseline_scholarship_count + 1,
        )
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, second.id).status,
            "approved",
        )
        source_ids = {
            row.source_id: row.scholarship_id
            for row in ScholarshipSourceRecord.query.all()
        }
        self.assertEqual(source_ids["nsp"], linked_scholarship.id)
        self.assertEqual(source_ids["karnataka_ssp_postmatric"], linked_scholarship.id)

    def test_manual_scholarships_are_protected_from_source_approval(self):
        scholarship = Scholarship(
            name="Example Scholarship Award",
            provider="Example Department",
            description="Manually managed record.",
            official_url="https://scholarships.gov.in/Students",
            information_url="https://scholarships.gov.in/Students",
            eligibility_criteria={},
            required_documents=[],
            education_levels=[],
            states=[],
            categories=[],
            active=True,
            information_verified=True,
            admin_managed=True,
        )
        db.session.add(scholarship)
        db.session.commit()

        self.sync_candidates([sample_candidate()])
        proposal = ScholarshipChangeProposal.query.filter_by(status="pending").one()
        token = self.csrf(self.admin_client, f"/admin/catalog-review/{proposal.id}")
        response = self.admin_client.post(
            f"/admin/catalog-review/{proposal.id}/approve",
            data={"csrf_token": token, "scholarship_id": str(scholarship.id)},
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(scholarship)
        self.assertEqual(scholarship.name, "Example Scholarship Award")
        self.assertTrue(scholarship.active)
        self.assertTrue(scholarship.information_verified)
        self.assertTrue(scholarship.admin_managed)
        self.assertEqual(
            db.session.get(ScholarshipChangeProposal, proposal.id).status,
            "pending",
        )

    def test_additive_migration_is_idempotent_and_preserves_existing_rows(self):
        engine = create_engine("sqlite://")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE scholarships (id INTEGER PRIMARY KEY, name VARCHAR(240) NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO scholarships (id, name) VALUES (1, 'Existing scholarship')"
            )
        self.assertTrue(migrate_catalog_automation_schema(engine))
        self.assertTrue(migrate_catalog_automation_schema(engine))
        with engine.connect() as connection:
            self.assertEqual(
                connection.exec_driver_sql(
                    "SELECT name FROM scholarships WHERE id=1"
                ).scalar_one(),
                "Existing scholarship",
            )
            tables = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertTrue({
                "scholarship_source_records",
                "catalog_sync_runs",
                "scholarship_change_proposals",
            }.issubset(tables))
            self.assertEqual(
                connection.exec_driver_sql("PRAGMA quick_check").scalar_one(),
                "ok",
            )
            self.assertEqual(
                connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall(),
                [],
            )
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
