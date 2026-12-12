import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app, oauth
from extensions import db
from models import Scholarship, User
from services.eligibility import evaluate_scholarship
from services.scholarship_service import _record_values


class EduBridgeStageFiveTests(unittest.TestCase):
    def profile(self, **overrides):
        values = {
            "age": 20,
            "gender": "Female",
            "state": "Karnataka",
            "education_level": "Undergraduate",
            "course": "B.Tech Computer Engineering",
            "academic_year": "1st year",
            "annual_family_income": 250000,
            "category": "OBC",
            "disability_status": "Not applicable",
            "marks_or_cgpa": "75%",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def scholarship(self, criteria, *, verified=True):
        return SimpleNamespace(
            name="Test criteria record",
            eligibility_criteria=criteria,
            information_verified=verified,
        )

    def test_income_and_age_boundaries_are_inclusive(self):
        rules = {"max_family_income": 250000, "min_age": 18, "max_age": 25}
        self.assertEqual(evaluate_scholarship(self.profile(), self.scholarship(rules)).status, "eligible")
        self.assertEqual(
            evaluate_scholarship(self.profile(annual_family_income=250001), self.scholarship(rules)).status,
            "ineligible",
        )
        self.assertEqual(evaluate_scholarship(self.profile(age=18), self.scholarship(rules)).status, "eligible")
        self.assertEqual(evaluate_scholarship(self.profile(age=25), self.scholarship(rules)).status, "eligible")
        self.assertEqual(evaluate_scholarship(self.profile(age=17), self.scholarship(rules)).status, "ineligible")
        self.assertEqual(evaluate_scholarship(self.profile(age=None), self.scholarship(rules)).status, "insufficient_information")

    def test_percentage_and_cgpa_threshold_boundaries(self):
        percentage_rules = {"min_marks_percent": 75}
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="75%"), self.scholarship(percentage_rules)).status, "eligible")
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="74.99%"), self.scholarship(percentage_rules)).status, "ineligible")
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="8.4 CGPA"), self.scholarship(percentage_rules)).status, "insufficient_information")

        cgpa_rules = {"min_cgpa": 7.5}
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="7.5 CGPA"), self.scholarship(cgpa_rules)).status, "eligible")
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="7.49 CGPA"), self.scholarship(cgpa_rules)).status, "ineligible")
        self.assertEqual(evaluate_scholarship(self.profile(marks_or_cgpa="75%"), self.scholarship(cgpa_rules)).status, "insufficient_information")

    def test_education_category_state_and_gender_mismatches_are_reported(self):
        cases = [
            ({"education_levels": ["Diploma"]}, {"education_level": "Undergraduate"}),
            ({"categories": ["SC"]}, {"category": "OBC"}),
            ({"states": ["Kerala"]}, {"state": "Karnataka"}),
            ({"genders": ["Male"]}, {"gender": "Female"}),
        ]
        for criteria, profile_values in cases:
            with self.subTest(criteria=criteria):
                result = evaluate_scholarship(self.profile(**profile_values), self.scholarship(criteria))
                self.assertEqual(result.status, "ineligible")
                self.assertTrue(result.reasons)

    def test_missing_and_unstructured_criteria_never_become_eligible(self):
        self.assertEqual(evaluate_scholarship(self.profile(), self.scholarship({})).status, "insufficient_information")
        self.assertEqual(
            evaluate_scholarship(self.profile(), self.scholarship({"summary": "Rules are described in the notice."})).status,
            "insufficient_information",
        )
        self.assertEqual(
            evaluate_scholarship(self.profile(), self.scholarship({"max_family_income": 300000}, verified=False)).status,
            "insufficient_information",
        )
        unresolved = evaluate_scholarship(
            self.profile(),
            self.scholarship({"max_family_income": 300000, "additional_checks": ["Confirm institution approval."]}),
        )
        self.assertEqual(unresolved.status, "potential")
        self.assertTrue(any("institution approval" in item for item in unresolved.advisories))

    def test_course_terms_use_word_boundaries(self):
        result = evaluate_scholarship(
            self.profile(course="B.Ed Special Education"),
            self.scholarship({"course_keywords": ["B.E."]}),
        )
        self.assertEqual(result.status, "insufficient_information")
        self.assertTrue(any("course meets" in item for item in result.missing))

    def test_catalog_rejects_missing_sources_and_unapproved_urls(self):
        records = json.loads(Path("data/scholarships.json").read_text(encoding="utf-8"))
        record = copy.deepcopy(records[0])
        self.assertTrue(_record_values(record)["information_verified"])

        record["source_checked_at"] = None
        with self.assertRaisesRegex(ValueError, "source_checked_at"):
            _record_values(record)

        record = copy.deepcopy(records[0])
        record["official_url"] = "https://scholarships.gov.in.evil.example/apply"
        with self.assertRaisesRegex(ValueError, "approved official portal"):
            _record_values(record)

    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "stage-five-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
            "GEMINI_API_KEY": None,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def test_security_headers_and_protected_route_matrix(self):
        landing = self.client.get("/")
        self.assertIn(b'href="#main-content"', landing.data)
        self.assertIn(b'aria-expanded="false"', landing.data)
        self.assertIn(b'<main id="main-content"', landing.data)
        response = self.client.get("/auth/login")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")

        protected = [
            "/dashboard", "/workspace/profile", "/workspace/explorer",
            "/workspace/eligibility", "/workspace/saved", "/workspace/tracker",
            "/workspace/settings", "/workspace/assistant",
        ]
        for path in protected:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 302)

        user = User(google_sub="stage5-protected-route", email="stage5-protected@example.edu", name="Student")
        db.session.add(user)
        db.session.commit()
        with self.client.session_transaction() as session:
            session["user_id"] = user.id
        assistant_alias = self.client.get("/workspace/ai-assistant")
        self.assertEqual(assistant_alias.status_code, 302)
        self.assertEqual(assistant_alias.location, "/workspace/assistant")
        private = self.client.get("/dashboard")
        self.assertIn("no-store", private.headers.get("Cache-Control", ""))
        self.assertIn("Cookie", private.headers.get("Vary", ""))
        self.assertIn(b'aria-current="page"', private.data)

    def test_oauth_provider_error_log_omits_exception_text(self):
        class FakeGoogle:
            def authorize_access_token(self):
                raise RuntimeError("sensitive-provider-detail")

        original_google = oauth.google
        oauth.google = FakeGoogle()
        try:
            with self.assertLogs(self.app.logger.name, level="ERROR") as captured:
                response = self.client.get("/auth/google/callback")
            self.assertEqual(response.status_code, 302)
            self.assertNotIn("sensitive-provider-detail", " ".join(captured.output))
            self.assertIn("RuntimeError", " ".join(captured.output))
        finally:
            oauth.google = original_google


if __name__ == "__main__":
    unittest.main()
