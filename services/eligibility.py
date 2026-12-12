"""Transparent comparison between a student profile and catalogued rules."""

from dataclasses import dataclass, field
from datetime import date, datetime
import re
from zoneinfo import ZoneInfo


STRUCTURED_RULE_FIELDS = {
    "categories",
    "genders",
    "max_family_income",
    "education_levels",
    "states",
    "course_keywords",
    "fresh_academic_years",
    "disability_min_percent",
    "min_age",
    "max_age",
    "min_marks_percent",
    "min_cgpa",
}

CRITERIA_METADATA_FIELDS = {
    "summary",
    "current_listing_url",
    "guideline_version",
    "verification_note",
    "additional_checks",
    "required_confirmations",
    "renewals_allowed",
}

STATUS_LABELS = {
    "eligible": "Likely eligible",
    "potential": "Potential match",
    "insufficient_information": "Additional information required",
    "ineligible": "Criteria not met",
}

STATUS_ORDER = {
    "eligible": 0,
    "potential": 1,
    "insufficient_information": 2,
    "ineligible": 3,
}


@dataclass
class CriterionCheck:
    key: str
    label: str
    outcome: str
    explanation: str


@dataclass
class EligibilityResult:
    scholarship: object
    status: str
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    checks: list[tuple[str, str]] = field(default_factory=list)
    criterion_checks: list[CriterionCheck] = field(default_factory=list)

    @property
    def status_label(self):
        return STATUS_LABELS.get(self.status, "Additional information required")

    @property
    def matched_criteria(self):
        return [check.label for check in self.criterion_checks if check.outcome == "met"]

    @property
    def matched_criteria_count(self):
        return sum(check.outcome == "met" for check in self.criterion_checks)

    @property
    def scored_criteria_count(self):
        return sum(check.outcome in {"met", "not_met"} for check in self.criterion_checks)

    @property
    def total_criteria_count(self):
        return len(self.criterion_checks)

    @property
    def unscored_criteria_count(self):
        return self.total_criteria_count - self.scored_criteria_count

    @property
    def score_percent(self):
        if not self.scored_criteria_count:
            return None
        return round(100 * self.matched_criteria_count / self.scored_criteria_count)


def profile_missing_fields(profile, full_name=""):
    values = {
        "Full name": full_name,
        "Age": getattr(profile, "age", None),
        "Gender": getattr(profile, "gender", None),
        "State": getattr(profile, "state", None),
        "District": getattr(profile, "district", None),
        "Education level": getattr(profile, "education_level", None),
        "Course or class": getattr(profile, "course", None),
        "Academic year": getattr(profile, "academic_year", None),
        "College or institution": getattr(profile, "institution", None),
        "Marks or CGPA": getattr(profile, "marks_or_cgpa", None),
        "Annual family income": getattr(profile, "annual_family_income", None),
        "Category": getattr(profile, "category", None),
    }
    return [label for label, value in values.items() if value in (None, "")]


def profile_completion(profile, full_name=""):
    total = 12
    missing = profile_missing_fields(profile, full_name)
    return round(((total - len(missing)) / total) * 100), missing


def _normalize(value):
    return " ".join(str(value or "").strip().casefold().split())


def _clean_term(value):
    return " ".join(re.sub(r"[^\w]+", " ", str(value or "").casefold()).split())


def _has_phrase(text, phrase):
    normalized_text = f" {_clean_term(text)} "
    normalized_phrase = f" {_clean_term(phrase)} "
    return normalized_phrase.strip() != "" and normalized_phrase in normalized_text


def _number_for_unit(value, expected_unit):
    """Parse one plain number with an optional percent/CGPA marker."""
    match = re.fullmatch(
        r"\s*(\d+(?:\.\d+)?)\s*(%|percent|cgpa|gpa|grade\s*points?)?\s*",
        str(value or ""),
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    number = float(match.group(1))
    unit = (match.group(2) or "").casefold().replace(" ", "")
    if expected_unit == "percent":
        if unit in {"cgpa", "gpa", "gradepoint", "gradepoints"} or not 0 <= number <= 100:
            return None
    elif expected_unit == "cgpa":
        if unit in {"%", "percent"} or not 0 <= number <= 10:
            return None
    return number


def _add_once(items, value):
    if value not in items:
        items.append(value)


def _record(result, key, label, outcome, explanation):
    result.criterion_checks.append(CriterionCheck(key, label, outcome, explanation))


def _valid_string_list(value):
    if value in (None, []):
        return [], True
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        return [], False
    return [item.strip() for item in value], True


def _integer_rule(value):
    if isinstance(value, bool):
        return None
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if str(value).strip() not in {str(parsed), f"+{parsed}"}:
        return None
    return parsed


def _profile_number(value, *, minimum=None, maximum=None):
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not parsed == parsed or (minimum is not None and parsed < minimum) or (maximum is not None and parsed > maximum):
        return None
    return parsed


def application_today():
    """Return the date used for EduBridge deadlines in the configured app timezone."""
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def evaluate_scholarship(profile, scholarship):
    """Compare only structured catalog rules; unknown evidence never earns points."""
    raw_criteria = getattr(scholarship, "eligibility_criteria", None)
    criteria_valid = isinstance(raw_criteria, dict)
    criteria = raw_criteria if criteria_valid else {}
    catalog_current = (
        criteria_valid
        and bool(getattr(scholarship, "information_verified", False))
        and not bool(criteria.get("verification_note"))
    )
    result = EligibilityResult(scholarship=scholarship, status="insufficient_information")
    failures = []
    needs_review = False

    def missing(key, label, explanation):
        _add_once(result.missing, explanation)
        _record(result, key, label, "missing", explanation)

    def unscored(key, label, explanation):
        _add_once(result.missing, explanation)
        _record(result, key, label, "unscored", explanation)

    def failed(key, label, explanation):
        if catalog_current:
            failures.append(explanation)
            _record(result, key, label, "not_met", explanation)
        else:
            result.reasons.append(explanation)
            _add_once(result.advisories, "Catalog eligibility rules need current official verification; this comparison is provisional.")
            _add_once(result.missing, "Current catalog rules must be confirmed before a match score or criteria conflict can be relied upon")
            _record(result, key, label, "unscored", explanation)

    def passed(key, label, explanation):
        result.reasons.append(explanation)
        if catalog_current:
            result.checks.append((label, "met"))
            _record(result, key, label, "met", explanation)
        else:
            result.checks.append((label, "needs_review"))
            _add_once(result.advisories, "Catalog eligibility rules need current official verification; this comparison is provisional.")
            _add_once(result.missing, "Current catalog rules must be confirmed before a match score or criteria conflict can be relied upon")
            _record(result, key, label, "unscored", explanation)

    def provisional(key, label, explanation):
        result.reasons.append(explanation)
        result.checks.append((label, "needs_review"))
        if catalog_current:
            _record(result, key, label, "needs_review", explanation)
        else:
            _add_once(result.advisories, "Catalog eligibility rules need current official verification; this comparison is provisional.")
            _add_once(result.missing, "Current catalog rules must be confirmed before a match score or criteria conflict can be relied upon")
            _record(result, key, label, "unscored", explanation)

    def list_rule(key, label):
        values, valid = _valid_string_list(criteria.get(key))
        if not valid:
            unscored(key, label, f"The catalogued {label.lower()} rule is not in a supported format.")
        return values, valid

    if not criteria_valid:
        _add_once(result.missing, "The catalog does not contain structured eligibility rules in a supported format")

    unknown_rule_keys = set(criteria) - STRUCTURED_RULE_FIELDS - CRITERIA_METADATA_FIELDS
    for rule_key in sorted(unknown_rule_keys):
        unscored(rule_key, "Unsupported catalog rule", "The catalog contains an eligibility rule this checker cannot evaluate.")

    allowed_categories, valid = list_rule("categories", "Category")
    if valid and allowed_categories and not any(_normalize(item) == "any" for item in allowed_categories):
        value = _normalize(getattr(profile, "category", None))
        allowed = {_normalize(item) for item in allowed_categories}
        if not value or value == "prefer not to say":
            missing("categories", "Category", "Your student category")
        elif value not in allowed:
            failed("categories", "Category", f"This scheme is for {', '.join(allowed_categories)} category students; your profile category is {getattr(profile, 'category', '')}.")
        else:
            passed("categories", "Category", f"Your {getattr(profile, 'category', '')} category matches the published category requirement.")

    allowed_genders, valid = list_rule("genders", "Gender")
    if valid and allowed_genders and not any(_normalize(item) == "any" for item in allowed_genders):
        value = _normalize(getattr(profile, "gender", None))
        allowed = {_normalize(item) for item in allowed_genders}
        if not value or value == "prefer not to say":
            missing("genders", "Gender", "Gender eligibility")
        elif value not in allowed:
            failed("genders", "Gender", f"The published rule is limited to {', '.join(allowed_genders)} candidates.")
        else:
            passed("genders", "Gender", "Your profile matches the published gender requirement.")

    income_limit_raw = criteria.get("max_family_income")
    if income_limit_raw is not None:
        income_limit = _integer_rule(income_limit_raw)
        if income_limit is None or income_limit < 0:
            unscored("max_family_income", "Family income", "Confirm the catalogued family-income limit with the official provider")
        else:
            income = _profile_number(getattr(profile, "annual_family_income", None), minimum=0)
            if income is None:
                missing("max_family_income", "Family income", "Annual family income")
            elif income > income_limit:
                failed("max_family_income", "Family income", f"Your annual family income is above the published limit of ₹{income_limit:,}.")
            else:
                passed("max_family_income", "Family income", f"Your annual family income is within the published limit of ₹{income_limit:,}.")

    allowed_levels, valid = list_rule("education_levels", "Education level")
    if valid and allowed_levels and not any(_normalize(item) == "any" for item in allowed_levels):
        value = _normalize(getattr(profile, "education_level", None))
        if not value:
            missing("education_levels", "Education level", "Education level")
        elif value not in {_normalize(item) for item in allowed_levels}:
            failed("education_levels", "Education level", f"This record is for {', '.join(allowed_levels)} students; your education level is {getattr(profile, 'education_level', '')}.")
        else:
            passed("education_levels", "Education level", f"Your {getattr(profile, 'education_level', '')} level matches the catalogued study level.")

    allowed_states, valid = list_rule("states", "State")
    if valid and allowed_states and not any(_normalize(item) == "any" for item in allowed_states):
        value = _normalize(getattr(profile, "state", None))
        if not value:
            missing("states", "State", "State or domicile")
        elif value not in {_normalize(item) for item in allowed_states}:
            failed("states", "State", f"This scheme portal is for {', '.join(allowed_states)} students; your profile state is {getattr(profile, 'state', '')}.")
        else:
            passed("states", "State", f"Your {getattr(profile, 'state', '')} state matches the listed region.")

    keywords, valid = list_rule("course_keywords", "Course scope")
    if valid and keywords:
        course = getattr(profile, "course", None)
        if not course:
            missing("course_keywords", "Course scope", "Course or class")
        elif not any(_has_phrase(course, keyword) for keyword in keywords):
            missing("course_keywords", "Course scope", "Confirm that your course meets the scheme's official course scope")
        else:
            explanation = "Your course description matches a catalogued course term; verify the official course scope."
            provisional("course_keywords", "Course scope", explanation)
            _add_once(result.advisories, "The checker cannot confirm institution approval or the provider's full course list.")
            needs_review = True

    allowed_years, valid = list_rule("fresh_academic_years", "Academic year")
    renewals_allowed = criteria.get("renewals_allowed")
    renewals_valid = renewals_allowed is None or isinstance(renewals_allowed, bool)
    if not renewals_valid:
        unscored("renewals_allowed", "Renewal eligibility", "The catalogued renewal rule is not in a supported format.")
    if valid and allowed_years:
        year = _normalize(getattr(profile, "academic_year", None))
        allowed = {_normalize(item) for item in allowed_years}
        if not year:
            missing("fresh_academic_years", "Academic year", "Academic year and entry route")
        elif year in allowed:
            passed("fresh_academic_years", "Academic year", "Your academic year matches a listed fresh-entry stage.")
        elif year in {"2nd year", "3rd year", "4th year", "5th year", "final year"} and renewals_allowed is True:
            missing("fresh_academic_years", "Academic year", "Confirm whether you are renewing an existing award; the fresh-entry rule is limited to the listed stages")
        elif not renewals_valid:
            missing("fresh_academic_years", "Academic year", "Confirm whether the catalogued academic-year rule permits your entry or renewal route")
        else:
            failed("fresh_academic_years", "Academic year", "The listed fresh-entry stages do not include your current academic year.")

    disability_minimum_raw = criteria.get("disability_min_percent")
    if disability_minimum_raw is not None:
        disability_minimum = _integer_rule(disability_minimum_raw)
        if disability_minimum is None or not 1 <= disability_minimum <= 100:
            unscored("disability_min_percent", "Disability threshold", "Confirm the catalogued disability threshold with the official provider")
        else:
            status = _normalize(getattr(profile, "disability_status", None))
            if not status or status in {"prefer not to say", "not sure"}:
                missing("disability_min_percent", "Disability threshold", f"Whether you have a benchmark-disability certificate of at least {disability_minimum}%")
            elif status in {"40% or more", "40 or more", "40%+", "benchmark disability (40% or more)"}:
                if disability_minimum <= 40:
                    explanation = f"Your profile indicates a certificate at the required {disability_minimum}% threshold."
                    provisional("disability_min_percent", "Disability threshold", explanation)
                    _add_once(result.advisories, "The official disability certificate and percentage must be verified by the provider.")
                    needs_review = True
                else:
                    missing("disability_min_percent", "Disability threshold", f"Confirm that your disability certificate meets the catalogued {disability_minimum}% threshold")
            elif status == "below 40%" and disability_minimum >= 40:
                failed("disability_min_percent", "Disability threshold", f"The scheme requires a benchmark-disability certificate of at least {disability_minimum}%.")
            elif status == "not applicable":
                failed("disability_min_percent", "Disability threshold", f"The scheme requires a benchmark-disability certificate of at least {disability_minimum}%.")
            else:
                missing("disability_min_percent", "Disability threshold", f"Confirm whether your profile meets the catalogued {disability_minimum}% disability threshold")

    age_min_raw = criteria.get("min_age")
    age_max_raw = criteria.get("max_age")
    if age_min_raw is not None or age_max_raw is not None:
        age_min = _integer_rule(age_min_raw) if age_min_raw is not None else None
        age_max = _integer_rule(age_max_raw) if age_max_raw is not None else None
        if (
            (age_min_raw is not None and (age_min is None or not 0 <= age_min <= 130))
            or (age_max_raw is not None and (age_max is None or not 0 <= age_max <= 130))
            or (age_min is not None and age_max is not None and age_min > age_max)
        ):
            unscored("age_range", "Age", "Confirm the catalogued age limit with the official provider")
        else:
            age = _profile_number(getattr(profile, "age", None), minimum=0, maximum=130)
            if age is None:
                missing("age_range", "Age", "Age")
            elif (age_min is not None and age < age_min) or (age_max is not None and age > age_max):
                if age_min is not None and age < age_min:
                    failed("age_range", "Age", f"The published minimum age is {age_min}.")
                else:
                    failed("age_range", "Age", f"The published maximum age is {age_max}.")
            else:
                passed("age_range", "Age", "Your age is within the published age range.")

    for criteria_key, unit, label in (
        ("min_marks_percent", "percent", "minimum marks percentage"),
        ("min_cgpa", "cgpa", "minimum CGPA"),
    ):
        threshold = criteria.get(criteria_key)
        if threshold is None:
            continue
        try:
            if isinstance(threshold, bool):
                raise ValueError
            threshold_value = float(threshold)
            maximum = 100 if unit == "percent" else 10
            if not 0 <= threshold_value <= maximum:
                raise ValueError
        except (TypeError, ValueError):
            unscored(criteria_key, label.title(), f"Confirm the catalogued {label} with the official provider")
            continue
        value = _number_for_unit(getattr(profile, "marks_or_cgpa", None), unit)
        if value is None:
            value_name = "percentage marks" if unit == "percent" else "CGPA"
            missing(criteria_key, label.title(), f"Enter your result as {value_name} to compare it with the published {label}")
        elif value < threshold_value:
            failed(criteria_key, label.title(), f"Your recorded {unit} is below the published {label} of {threshold_value:g}.")
        else:
            passed(criteria_key, label.title(), f"Your recorded {unit} meets the published {label} of {threshold_value:g}.")

    additional_checks, checks_valid = _valid_string_list(criteria.get("additional_checks"))
    if not checks_valid:
        _add_once(result.missing, "The catalogued provider checks are not in a supported format")
    elif additional_checks:
        result.advisories.extend(additional_checks)
        needs_review = True

    required_confirmations, confirmations_valid = _valid_string_list(criteria.get("required_confirmations"))
    if not confirmations_valid:
        _add_once(result.missing, "The catalogued confirmation requirements are not in a supported format")
    else:
        for requirement in required_confirmations:
            _add_once(result.missing, requirement)

    version_note = criteria.get("verification_note")
    if version_note:
        if isinstance(version_note, str):
            _add_once(result.advisories, version_note)
        _add_once(result.missing, "Confirm the latest official notice and current-cycle rules before relying on this comparison")

    if not getattr(scholarship, "information_verified", False):
        _add_once(result.advisories, "Catalog information is marked unverified; confirm all scheme-specific details on the official portal.")
        _add_once(result.missing, "Current scheme information has not been verified in the catalog")

    if not result.criterion_checks:
        _add_once(result.missing, "The catalog does not contain enough structured eligibility rules for a reliable comparison")
    elif result.scored_criteria_count == 0 and not any(check.outcome == "missing" for check in result.criterion_checks):
        _add_once(result.missing, "No eligibility criteria could be scored from the available structured rules")

    if failures:
        result.status = "ineligible"
        result.reasons = failures + result.reasons
        result.checks.append(("Overall profile match", "not_met"))
    elif result.missing or result.scored_criteria_count == 0:
        result.status = "insufficient_information"
        result.checks.append(("Overall profile match", "insufficient_information"))
    elif needs_review:
        result.status = "potential"
        result.checks.append(("Overall profile match", "needs_review"))
    else:
        result.status = "eligible"
        result.reasons.append("The profile details provided match the catalogued eligibility criteria.")
        result.checks.append(("Overall profile match", "met"))
    return result


def rank_results(results, *, today=None):
    """Rank results by evidence status, score, coverage, then future deadline."""
    today = today or application_today()

    def sort_key(result):
        score = result.score_percent
        coverage = (
            result.scored_criteria_count / result.total_criteria_count
            if result.total_criteria_count else 0
        )
        deadline = getattr(result.scholarship, "deadline", None)
        if deadline is None:
            deadline_order = (2, 0)
        elif deadline < today:
            deadline_order = (1, 0)
        else:
            deadline_order = (0, (deadline - today).days)
        return (
            STATUS_ORDER.get(result.status, STATUS_ORDER["insufficient_information"]),
            -(score if score is not None else -1),
            -coverage,
            *deadline_order,
            (getattr(result.scholarship, "name", "") or "").casefold(),
            getattr(result.scholarship, "id", 0) or 0,
        )

    return sorted(results, key=sort_key)


def evaluate_all(profile, scholarships, *, today=None):
    return rank_results(
        [evaluate_scholarship(profile, scholarship) for scholarship in scholarships],
        today=today,
    )
