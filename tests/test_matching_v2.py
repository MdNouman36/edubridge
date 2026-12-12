import unittest
from datetime import date
from types import SimpleNamespace

from services.eligibility import evaluate_scholarship, rank_results


class ScholarshipMatchingV2Tests(unittest.TestCase):
    def profile(self, **overrides):
        values = {
            "age": 20,
            "gender": "Female",
            "state": "Karnataka",
            "education_level": "Undergraduate",
            "course": "B.Tech Computer Engineering",
            "academic_year": "1st year",
            "marks_or_cgpa": "80%",
            "annual_family_income": 200000,
            "category": "OBC",
            "disability_status": "Not applicable",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def scholarship(self, criteria, *, verified=True, deadline=None, name="Scholarship"):
        return SimpleNamespace(
            id=abs(hash(name)) % 100000,
            name=name,
            provider="Test provider",
            eligibility_criteria=criteria,
            information_verified=verified,
            deadline=deadline,
        )

    def test_score_shows_exact_matched_and_scored_rule_counts(self):
        criteria = {
            "genders": ["Female"],
            "education_levels": ["Undergraduate"],
            "max_family_income": 250000,
            "min_marks_percent": 75,
        }
        result = evaluate_scholarship(self.profile(), self.scholarship(criteria))

        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.score_percent, 100)
        self.assertEqual(result.matched_criteria_count, 4)
        self.assertEqual(result.scored_criteria_count, 4)
        self.assertEqual(result.total_criteria_count, 4)
        self.assertEqual(result.unscored_criteria_count, 0)
        self.assertCountEqual(
            result.matched_criteria,
            ["Gender", "Education level", "Family income", "Minimum Marks Percentage"],
        )
        self.assertTrue(all(check.outcome == "met" for check in result.criterion_checks))

    def test_missing_profile_data_cannot_be_overridden_by_a_high_score(self):
        result = evaluate_scholarship(
            self.profile(annual_family_income=None),
            self.scholarship({"genders": ["Female"], "max_family_income": 250000}),
        )

        self.assertEqual(result.status, "insufficient_information")
        self.assertEqual(result.score_percent, 100)
        self.assertEqual(result.matched_criteria_count, 1)
        self.assertEqual(result.scored_criteria_count, 1)
        self.assertEqual(result.total_criteria_count, 2)
        self.assertEqual(result.unscored_criteria_count, 1)
        self.assertIn("Annual family income", result.missing)

    def test_known_mandatory_failure_overrides_missing_fields_and_score(self):
        result = evaluate_scholarship(
            self.profile(gender="Male", annual_family_income=None),
            self.scholarship({"genders": ["Female"], "max_family_income": 250000}),
        )

        self.assertEqual(result.status, "ineligible")
        self.assertEqual(result.score_percent, 0)
        self.assertEqual(result.scored_criteria_count, 1)
        self.assertEqual(result.matched_criteria_count, 0)
        self.assertTrue(any("limited to Female" in reason for reason in result.reasons))
        self.assertIn("Annual family income", result.missing)

    def test_potential_requires_scored_profile_rules_and_discloses_manual_checks(self):
        result = evaluate_scholarship(
            self.profile(),
            self.scholarship({
                "max_family_income": 250000,
                "additional_checks": ["Confirm the institution is on the current provider list."],
            }),
        )

        self.assertEqual(result.status, "potential")
        self.assertEqual(result.score_percent, 100)
        self.assertEqual(result.matched_criteria, ["Family income"])
        self.assertTrue(any("current provider list" in item for item in result.advisories))

    def test_empty_unstructured_and_unverified_catalog_data_is_insufficient(self):
        empty = evaluate_scholarship(self.profile(), self.scholarship({}))
        unstructured = evaluate_scholarship(
            self.profile(), self.scholarship({"summary": "See the official notice."})
        )
        unverified = evaluate_scholarship(
            self.profile(), self.scholarship({"max_family_income": 250000}, verified=False)
        )

        for result in (empty, unstructured, unverified):
            with self.subTest(status=result.status, missing=result.missing):
                self.assertEqual(result.status, "insufficient_information")
        self.assertIsNone(empty.score_percent)
        self.assertIsNone(unstructured.score_percent)
        self.assertIsNone(unverified.score_percent)
        self.assertEqual(unverified.scored_criteria_count, 0)
        self.assertEqual(unverified.unscored_criteria_count, 1)

    def test_stale_verification_note_prevents_score_and_definitive_mismatch(self):
        result = evaluate_scholarship(
            self.profile(gender="Male"),
            self.scholarship({
                "genders": ["Female"],
                "verification_note": "Confirm the current academic-year notice.",
            }),
        )

        self.assertEqual(result.status, "insufficient_information")
        self.assertIsNone(result.score_percent)
        self.assertEqual(result.matched_criteria_count, 0)
        self.assertEqual(result.scored_criteria_count, 0)
        self.assertEqual(result.unscored_criteria_count, 1)
        self.assertTrue(any("provisional" in item.lower() for item in result.advisories))
        self.assertIn("Current catalog rules must be confirmed before a match score or criteria conflict can be relied upon", result.missing)

    def test_unknown_and_malformed_catalog_rules_are_never_scored_as_matches(self):
        unknown = evaluate_scholarship(
            self.profile(),
            self.scholarship({"min_age": 18, "minimum_gpa": 7.0}),
        )
        malformed = evaluate_scholarship(
            self.profile(),
            self.scholarship({"genders": "Female", "max_family_income": "250000.5"}),
        )

        self.assertEqual(unknown.status, "insufficient_information")
        self.assertEqual(unknown.score_percent, 100)
        self.assertEqual(unknown.scored_criteria_count, 1)
        self.assertEqual(unknown.unscored_criteria_count, 1)
        self.assertTrue(any("cannot evaluate" in item for item in unknown.missing))
        self.assertEqual(malformed.status, "insufficient_information")
        self.assertIsNone(malformed.score_percent)
        self.assertTrue(any("not in a supported format" in item for item in malformed.missing))

    def test_disability_profile_does_not_prove_a_higher_numeric_threshold(self):
        result = evaluate_scholarship(
            self.profile(disability_status="40% or more"),
            self.scholarship({"disability_min_percent": 60}),
        )

        self.assertEqual(result.status, "insufficient_information")
        self.assertIsNone(result.score_percent)
        self.assertTrue(any("60%" in item for item in result.missing))

    def test_any_rule_is_not_counted_and_zero_income_is_a_real_value(self):
        result = evaluate_scholarship(
            self.profile(annual_family_income=0),
            self.scholarship({"categories": ["Any"], "max_family_income": 0}),
        )

        self.assertEqual(result.status, "eligible")
        self.assertEqual(result.matched_criteria_count, 1)
        self.assertEqual(result.scored_criteria_count, 1)
        self.assertEqual(result.score_percent, 100)

    def test_rank_orders_status_before_score_and_deadline_ties(self):
        today = date(2026, 11, 28)
        eligible_soon = evaluate_scholarship(
            self.profile(),
            self.scholarship({"genders": ["Female"]}, deadline=date(2026, 12, 1), name="Soon"),
        )
        eligible_later = evaluate_scholarship(
            self.profile(),
            self.scholarship({"genders": ["Female"]}, deadline=date(2026, 12, 20), name="Later"),
        )
        potential = evaluate_scholarship(
            self.profile(),
            self.scholarship(
                {"max_family_income": 250000, "additional_checks": ["Provider review"]},
                deadline=date(2026, 11, 29),
                name="Potential",
            ),
        )
        ineligible = evaluate_scholarship(
            self.profile(gender="Male"),
            self.scholarship({"genders": ["Female"]}, deadline=date(2026, 11, 28), name="Ineligible"),
        )

        ranked = rank_results([ineligible, eligible_later, potential, eligible_soon], today=today)
        self.assertEqual(
            [result.scholarship.name for result in ranked],
            ["Soon", "Later", "Potential", "Ineligible"],
        )

    def test_no_profile_returns_insufficient_information_not_eligibility(self):
        result = evaluate_scholarship(None, self.scholarship({"genders": ["Female"]}))

        self.assertEqual(result.status, "insufficient_information")
        self.assertIsNone(result.score_percent)
        self.assertTrue(result.missing)


if __name__ == "__main__":
    unittest.main()
