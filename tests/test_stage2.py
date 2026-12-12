import re
import unittest
from datetime import date
from unittest.mock import patch
from urllib.parse import urlencode

from app import create_app, oauth
from extensions import db
from models import Scholarship, StudentProfile, User
from services.eligibility import evaluate_all
from services.scholarship_service import sync_catalog


class EduBridgeStageTwoTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "unittest-session-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()
        self.user = User(google_sub="stage2-test-user", email="stage2-test@example.edu", name="Test Student")
        db.session.add(self.user)
        db.session.commit()
        self.user_id = self.user.id
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = self.user_id

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def csrf_token(self, path="/workspace/profile"):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def profile_form(self, token, **overrides):
        data = {
            "csrf_token": token,
            "full_name": "Asha Student",
            "age": "19",
            "gender": "Female",
            "state": "Karnataka",
            "district": "Bengaluru Urban",
            "education_level": "Undergraduate",
            "course": "B.Tech Artificial Intelligence and Machine Learning",
            "academic_year": "1st year",
            "institution": "Example Engineering College",
            "marks_or_cgpa": "86%",
            "annual_family_income": "200000",
            "category": "OBC",
            "disability_status": "40% or more",
        }
        data.update(overrides)
        return data

    def save_profile(self, **overrides):
        token = self.csrf_token()
        response = self.client.post("/workspace/profile", data=self.profile_form(token, **overrides))
        self.assertEqual(response.status_code, 302)
        return response

    def test_catalog_loads_idempotently_from_official_records(self):
        self.assertEqual(Scholarship.query.count(), 6)
        sync_catalog()
        self.assertEqual(Scholarship.query.count(), 6)
        for scholarship in Scholarship.query.all():
            self.assertTrue(scholarship.official_url.startswith(("https://scholarships.gov.in/", "https://ssp.postmatric.karnataka.gov.in")))
            self.assertTrue(scholarship.information_url.startswith(("https://scholarships.gov.in/", "https://ssp.postmatric.karnataka.gov.in")))
            expected_source_date = date(2026, 11, 14) if scholarship.name != "Karnataka SSP — Departmental Scholarship Directory" else date(2026, 11, 13)
            self.assertEqual(scholarship.source_checked_at, expected_source_date)
        karnataka_directory = Scholarship.query.filter_by(name="Karnataka SSP — Departmental Scholarship Directory").one()
        self.assertFalse(karnataka_directory.information_verified)
        self.assertIsNone(karnataka_directory.deadline)
        top_class = Scholarship.query.filter(Scholarship.name.like("PM-YASASVI%College%")).one()
        self.assertIn("₹3.72 lakh", top_class.benefits)

    def test_profile_create_edit_validation_and_csrf(self):
        self.assertEqual(self.client.get("/workspace/profile").status_code, 200)
        token = self.csrf_token()
        rejected = self.client.post("/workspace/profile", data=self.profile_form("invalid"))
        self.assertEqual(rejected.status_code, 302)
        self.assertIsNone(StudentProfile.query.filter_by(user_id=self.user_id).one_or_none())

        invalid = self.client.post("/workspace/profile", data=self.profile_form(token, age="999"))
        self.assertEqual(invalid.status_code, 200)
        self.assertIn(b"Enter an age between 10 and 100", invalid.data)
        self.assertIn(b'id="profile-errors" role="alert"', invalid.data)
        self.assertIn(b'aria-invalid="true" aria-describedby="error-age"', invalid.data)
        self.assertIsNone(StudentProfile.query.filter_by(user_id=self.user_id).one_or_none())

        self.save_profile()
        profile = StudentProfile.query.filter_by(user_id=self.user_id).one()
        self.assertEqual(self.user.name, "Asha Student")
        self.assertEqual(profile.annual_family_income, 200000)
        self.assertEqual(profile.education_level, "Undergraduate")
        self.assertEqual(profile.disability_status, "40% or more")
        self.assertEqual(
            (profile.age, profile.gender, profile.state, profile.district),
            (19, "Female", "Karnataka", "Bengaluru Urban"),
        )
        self.assertEqual(
            (profile.course, profile.academic_year, profile.institution, profile.marks_or_cgpa, profile.category),
            ("B.Tech Artificial Intelligence and Machine Learning", "1st year", "Example Engineering College", "86%", "OBC"),
        )

        token = self.csrf_token()
        edited = self.client.post("/workspace/profile", data=self.profile_form(token, district="Mysuru", age="20"))
        self.assertEqual(edited.status_code, 302)
        profile = StudentProfile.query.filter_by(user_id=self.user_id).one()
        self.assertEqual((profile.age, profile.district), (20, "Mysuru"))

    def test_explorer_search_and_filters(self):
        self.save_profile(annual_family_income="5000000")
        all_rows = self.client.get("/workspace/explorer")
        self.assertEqual(all_rows.status_code, 200)
        self.assertEqual(Scholarship.query.count(), 6)
        self.assertIn(b"AICTE Pragati", all_rows.data)
        self.assertIn(b"PM-YASASVI", all_rows.data)
        self.assertIn(b"Apply on official portal", all_rows.data)

        search = self.client.get("/workspace/explorer?q=Pragati")
        self.assertEqual(search.status_code, 200)
        self.assertIn(b"AICTE Pragati", search.data)
        self.assertNotIn(b"PM-YASASVI", search.data)

        income_filter = self.client.get("/workspace/explorer?income_fit=1")
        self.assertEqual(income_filter.status_code, 200)
        self.assertIn(b"No scholarships match", income_filter.data)

        filters = urlencode({"education_level": "Diploma", "scholarship_type": "Merit-based · Technical education", "deadline_window": "30"})
        with patch("routes.workspace.application_today", return_value=date(2026, 11, 28)):
            diploma_filter = self.client.get(f"/workspace/explorer?{filters}")
        self.assertEqual(diploma_filter.status_code, 200)
        self.assertIn(b"Technical Diploma", diploma_filter.data)
        self.assertNotIn(b"Technical Degree", diploma_filter.data)

        region_filter = self.client.get("/workspace/explorer?state=Karnataka")
        self.assertEqual(region_filter.status_code, 200)
        card_titles = re.findall(rb"<h2>(.*?)</h2>", region_filter.data)
        self.assertIn("Karnataka SSP — Departmental Scholarship Directory".encode(), card_titles)
        self.assertIn("AICTE Pragati Scholarship for Girl Students — Technical Degree".encode(), card_titles)

        category_filter = self.client.get("/workspace/explorer?category=OBC")
        self.assertEqual(category_filter.status_code, 200)
        self.assertIn("PM-YASASVI".encode(), category_filter.data)

        with patch("routes.workspace.application_today", return_value=date(2026, 11, 28)):
            deadline_filter = self.client.get("/workspace/explorer?deadline_window=30")
        self.assertEqual(deadline_filter.status_code, 200)
        self.assertIn("30 Nov 2026".encode(), deadline_filter.data)
        self.assertNotIn("Karnataka SSP".encode(), deadline_filter.data)

    def test_explorer_reset_returns_to_clean_url_and_default_filter_values(self):
        self.save_profile(annual_family_income="200000")
        filtered_url = "/workspace/explorer?q=Pragati&education_level=Undergraduate&state=Karnataka&category=OBC&scholarship_type=Merit-based%20%C2%B7%20Technical%20education&deadline_window=30&income_fit=1"
        with patch("routes.workspace.application_today", return_value=date(2026, 11, 28)):
            filtered = self.client.get(filtered_url)
        self.assertEqual(filtered.status_code, 200)
        self.assertIn(b'value="Pragati"', filtered.data)
        self.assertIn(b'name="income_fit" value="1" checked', filtered.data)

        reset_match = re.search(rb'<a class="filter-reset" href="([^"]+)"', filtered.data)
        self.assertIsNotNone(reset_match)
        reset_href = reset_match.group(1).decode()
        self.assertEqual(reset_href, "/workspace/explorer")

        with patch("routes.workspace.application_today", return_value=date(2026, 11, 28)):
            reset_page = self.client.get(reset_href)
        self.assertEqual(reset_page.status_code, 200)
        self.assertEqual(reset_page.request.query_string, b"")
        self.assertIn(b'value="" placeholder="Name, provider, or course"', reset_page.data)
        income_input = re.search(rb'<input type="checkbox" name="income_fit" value="1"([^>]*)>', reset_page.data)
        self.assertIsNotNone(income_input)
        self.assertNotIn(b"checked", income_input.group(1))
        self.assertIn(b"PM-YASASVI", reset_page.data)
        self.assertIn(b"Karnataka SSP", reset_page.data)

    def test_explorer_uses_ranked_match_data_without_changing_filters_or_save_actions(self):
        self.save_profile()
        query = urlencode({"scholarship_type": "Merit-based · Technical education"})
        response = self.client.get(f"/workspace/explorer?{query}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Best profile match", response.data)
        self.assertIn(b"PROFILE MATCH SCORE", response.data)
        self.assertIn(b"Additional information required", response.data)
        self.assertIn(b"Save", response.data)
        self.assertNotIn(b"Karnataka SSP", response.data)

    def test_match_explanation_renders_on_scholarship_detail_and_saved_pages(self):
        self.save_profile()
        scholarship = Scholarship.query.filter_by(
            name="AICTE Pragati Scholarship for Girl Students — Technical Degree"
        ).one()
        token = self.csrf_token("/workspace/explorer")
        saved = self.client.post(
            f"/workspace/saved/{scholarship.id}/save",
            data={"csrf_token": token},
        )
        self.assertEqual(saved.status_code, 302)

        detail = self.client.get(f"/workspace/scholarships/{scholarship.id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Transparent profile match", detail.data)
        self.assertIn(b"No score can be calculated", detail.data)
        self.assertIn(b"Additional information required", detail.data)

        saved_page = self.client.get("/workspace/saved")
        self.assertEqual(saved_page.status_code, 200)
        self.assertIn(b"Additional information required", saved_page.data)
        self.assertIn(b"profile or catalog needs more information", saved_page.data)

    def test_eligibility_engine_explains_matches_missing_details_and_conflicts(self):
        self.save_profile(annual_family_income="500000", category="General", disability_status="Not applicable")
        profile = StudentProfile.query.filter_by(user_id=self.user_id).one()
        outcomes = {item.scholarship.name: item for item in evaluate_all(profile, Scholarship.query.all())}
        for outcome in outcomes.values():
            criteria = outcome.scholarship.eligibility_criteria or {}
            if criteria.get("verification_note") or not outcome.scholarship.information_verified:
                self.assertEqual(outcome.status, "insufficient_information")
                self.assertIsNone(outcome.score_percent)
        self.assertEqual(outcomes["AICTE Pragati Scholarship for Girl Students — Technical Degree"].status, "insufficient_information")
        self.assertEqual(outcomes["AICTE Saksham Scholarship — Specially-Abled Technical Degree Students"].status, "insufficient_information")
        self.assertEqual(outcomes["PM-YASASVI Top Class Education in College — OBC, EBC and DNT Students"].status, "insufficient_information")
        for name in (
            "AICTE Saksham Scholarship — Specially-Abled Technical Degree Students",
            "PM-YASASVI Top Class Education in College — OBC, EBC and DNT Students",
        ):
            self.assertIsNone(outcomes[name].score_percent)
            self.assertEqual(outcomes[name].scored_criteria_count, 0)
        self.assertEqual(outcomes["Karnataka SSP — Departmental Scholarship Directory"].status, "insufficient_information")
        self.assertTrue(any("specific Karnataka SSP scheme" in item for item in outcomes["Karnataka SSP — Departmental Scholarship Directory"].missing))
        self.assertTrue(outcomes["AICTE Pragati Scholarship for Girl Students — Technical Degree"].missing)
        self.assertTrue(outcomes["AICTE Pragati Scholarship for Girl Students — Technical Degree"].advisories)

        page = self.client.get("/workspace/eligibility")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Potential match", page.data)
        self.assertIn(b"score never changes the status", page.data.lower())

        self.save_profile(annual_family_income="200000", category="OBC", disability_status="40% or more")
        profile = StudentProfile.query.filter_by(user_id=self.user_id).one()
        outcomes = {item.scholarship.name: item.status for item in evaluate_all(profile, Scholarship.query.all())}
        self.assertEqual(outcomes["PM-YASASVI Top Class Education in College — OBC, EBC and DNT Students"], "insufficient_information")
        self.assertEqual(outcomes["AICTE Saksham Scholarship — Specially-Abled Technical Degree Students"], "insufficient_information")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

    def test_incomplete_profile_shows_missing_information(self):
        page = self.client.get("/workspace/eligibility")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Your overall profile is 8% complete", page.data)
        self.assertIn(b"Annual family income", page.data)
        self.assertIn(b"Complete profile", page.data)
        outcomes = evaluate_all(None, Scholarship.query.all())
        self.assertTrue(all(result.status == "insufficient_information" for result in outcomes))
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"MORE INFORMATION", dashboard.data)

    def test_google_renewal_preserves_profile_display_name(self):
        self.user.name = "Student Edited Name"
        db.session.commit()

        class FakeGoogle:
            def authorize_access_token(self):
                return {"userinfo": {
                    "sub": "stage2-test-user",
                    "email": "stage2-test@example.edu",
                    "email_verified": True,
                    "name": "Original Google Name",
                }}

        original_google = oauth.google
        oauth.google = FakeGoogle()
        try:
            response = self.client.get("/auth/google/callback")
            db.session.refresh(self.user)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.user.name, "Student Edited Name")
        finally:
            oauth.google = original_google


if __name__ == "__main__":
    unittest.main()
