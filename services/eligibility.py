"""Transparent comparison between a student profile and catalogued rules."""

from dataclasses import dataclass, field
import re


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


@dataclass
class EligibilityResult:
    scholarship: object
    status: str
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    checks: list[tuple[str, str]] = field(default_factory=list)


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


def evaluate_scholarship(profile, scholarship):
    """Return an informational match; unresolved criteria stay provisional."""
    criteria = scholarship.eligibility_criteria or {}
    if not isinstance(criteria, dict):
        criteria = {}
    result = EligibilityResult(scholarship=scholarship, status="potential")
    failures = []
    compared_rules = 0
    needs_review = False

    allowed_categories = criteria.get("categories") or []
    if allowed_categories and not any(_normalize(item) == "any" for item in allowed_categories):
        compared_rules += 1
        value = _normalize(getattr(profile, "category", None))
        allowed = {_normalize(item) for item in allowed_categories}
        if not value or value == "prefer not to say":
            result.missing.append("Your student category")
        elif value not in allowed:
            failures.append(f"This scheme is for {', '.join(allowed_categories)} category students; your profile category is {getattr(profile, 'category', '')}.")
        else:
            result.reasons.append(f"Your {getattr(profile, 'category', '')} category matches the published category requirement.")
            result.checks.append(("Category", "met"))

    allowed_genders = criteria.get("genders") or []
    if allowed_genders:
        compared_rules += 1
        value = _normalize(getattr(profile, "gender", None))
        allowed = {_normalize(item) for item in allowed_genders}
        if not value or value == "prefer not to say":
            result.missing.append("Gender eligibility")
        elif value not in allowed:
            failures.append(f"The published rule is limited to {', '.join(allowed_genders)} candidates.")
        else:
            result.reasons.append("Your profile matches the published gender requirement.")
            result.checks.append(("Gender", "met"))

    income_limit = criteria.get("max_family_income")
    if income_limit is not None:
        compared_rules += 1
        income = getattr(profile, "annual_family_income", None)
        try:
            income_limit = int(income_limit)
        except (TypeError, ValueError):
            result.missing.append("Confirm the catalogued family-income limit with the official provider")
            needs_review = True
        else:
            if income is None:
                result.missing.append("Annual family income")
            elif income > income_limit:
                failures.append(f"Your annual family income is above the published limit of ₹{income_limit:,}.")
            else:
                result.reasons.append(f"Your annual family income is within the published limit of ₹{income_limit:,}.")
                result.checks.append(("Family income", "met"))

    allowed_levels = criteria.get("education_levels") or []
    if allowed_levels and not any(_normalize(item) == "any" for item in allowed_levels):
        compared_rules += 1
        value = _normalize(getattr(profile, "education_level", None))
        if not value:
            result.missing.append("Education level")
        elif value not in {_normalize(item) for item in allowed_levels}:
            failures.append(f"This record is for {', '.join(allowed_levels)} students; your education level is {getattr(profile, 'education_level', '')}.")
        else:
            result.reasons.append(f"Your {getattr(profile, 'education_level', '')} level matches the catalogued study level.")
            result.checks.append(("Education level", "met"))

    allowed_states = criteria.get("states") or []
    if allowed_states and not any(_normalize(item) == "any" for item in allowed_states):
        compared_rules += 1
        value = _normalize(getattr(profile, "state", None))
        allowed = {_normalize(item) for item in allowed_states}
        if not value:
            result.missing.append("State or domicile")
        elif value not in allowed:
            failures.append(f"This scheme portal is for {', '.join(allowed_states)} students; your profile state is {getattr(profile, 'state', '')}.")
        else:
            result.reasons.append(f"Your {getattr(profile, 'state', '')} state matches the listed region.")
            result.checks.append(("State", "met"))

    keywords = criteria.get("course_keywords") or []
    if keywords:
        compared_rules += 1
        course = getattr(profile, "course", None)
        if not course:
            result.missing.append("Course or class")
        elif not any(_has_phrase(course, keyword) for keyword in keywords):
            result.missing.append("Confirm that your course meets the scheme's official course scope")
        else:
            result.reasons.append("Your course description matches a catalogued course term; verify the official course scope.")
            result.checks.append(("Course scope", "matched term"))
            _add_once(result.advisories, "The checker cannot confirm institution approval or the provider's full course list.")
            needs_review = True

    allowed_years = criteria.get("fresh_academic_years") or []
    if allowed_years:
        compared_rules += 1
        year = _normalize(getattr(profile, "academic_year", None))
        allowed = {_normalize(item) for item in allowed_years}
        if not year:
            result.missing.append("Academic year and entry route")
        elif year in allowed:
            result.reasons.append("Your academic year matches a listed fresh-entry stage.")
            result.checks.append(("Entry year", "met"))
        elif year in {"2nd year", "3rd year", "4th year", "5th year", "final year"} and criteria.get("renewals_allowed"):
            result.missing.append("Confirm whether you are renewing an existing award; the fresh-entry rule is limited to the listed stages")
        else:
            failures.append("The listed fresh-entry stages do not include your current academic year.")

    disability_minimum = criteria.get("disability_min_percent")
    if disability_minimum:
        compared_rules += 1
        status = _normalize(getattr(profile, "disability_status", None))
        try:
            disability_minimum = int(disability_minimum)
        except (TypeError, ValueError):
            result.missing.append("Confirm the catalogued disability threshold with the official provider")
            needs_review = True
        else:
            if not status or status in {"prefer not to say", "not sure"}:
                result.missing.append(f"Whether you have a benchmark-disability certificate of at least {disability_minimum}%")
            elif status in {"yes", "40% or more", "40 or more", "40%+", "benchmark disability (40% or more)"} and disability_minimum <= 40:
                result.reasons.append(f"Your profile indicates a certificate at the required {disability_minimum}% threshold.")
                result.checks.append(("Disability threshold", "profile indicates match"))
                _add_once(result.advisories, "The official disability certificate and percentage must be verified by the provider.")
                needs_review = True
            else:
                failures.append(f"The scheme requires a benchmark-disability certificate of at least {disability_minimum}%.")

    age_min = criteria.get("min_age")
    age_max = criteria.get("max_age")
    if age_min is not None or age_max is not None:
        compared_rules += 1
        age = getattr(profile, "age", None)
        try:
            age_min_value = int(age_min) if age_min is not None else None
            age_max_value = int(age_max) if age_max is not None else None
        except (TypeError, ValueError):
            result.missing.append("Confirm the catalogued age limit with the official provider")
            needs_review = True
        else:
            if age is None:
                result.missing.append("Age")
            elif (age_min_value is not None and age < age_min_value) or (age_max_value is not None and age > age_max_value):
                if age_min_value is not None and age < age_min_value:
                    failures.append(f"The published minimum age is {age_min_value}.")
                else:
                    failures.append(f"The published maximum age is {age_max_value}.")
            else:
                result.reasons.append("Your age is within the published age range.")
                result.checks.append(("Age", "met"))

    for criteria_key, unit, label in (
        ("min_marks_percent", "percent", "minimum marks percentage"),
        ("min_cgpa", "cgpa", "minimum CGPA"),
    ):
        threshold = criteria.get(criteria_key)
        if threshold is None:
            continue
        compared_rules += 1
        try:
            threshold_value = float(threshold)
            maximum = 100 if unit == "percent" else 10
            if not 0 <= threshold_value <= maximum:
                raise ValueError
        except (TypeError, ValueError):
            result.missing.append(f"Confirm the catalogued {label} with the official provider")
            needs_review = True
            continue
        value = _number_for_unit(getattr(profile, "marks_or_cgpa", None), unit)
        if value is None:
            value_name = "percentage marks" if unit == "percent" else "CGPA"
            result.missing.append(f"Enter your result as {value_name} to compare it with the published {label}")
        elif value < threshold_value:
            failures.append(f"Your recorded {unit} is below the published {label} of {threshold_value:g}.")
        else:
            result.reasons.append(f"Your recorded {unit} meets the published {label} of {threshold_value:g}.")
            result.checks.append((label.title(), "met"))

    additional_checks = criteria.get("additional_checks") or []
    if additional_checks:
        result.advisories.extend(additional_checks)
        needs_review = True

    required_confirmations = criteria.get("required_confirmations") or []
    for requirement in required_confirmations:
        _add_once(result.missing, requirement)

    version_note = criteria.get("verification_note")
    if version_note:
        _add_once(result.advisories, version_note)
        _add_once(result.missing, "Confirm the latest official notice and current-cycle rules before relying on this comparison")
        needs_review = True

    if not getattr(scholarship, "information_verified", True):
        _add_once(result.advisories, "Catalog information is marked unverified; confirm all scheme-specific details on the official portal.")
        _add_once(result.missing, "Current scheme information has not been verified in the catalog")
        needs_review = True

    if not compared_rules:
        _add_once(result.missing, "The catalog does not contain enough structured eligibility rules for a reliable comparison")
        needs_review = True

    # Scheme conditions not represented by profile fields must not be assumed true.
    if needs_review and not failures and not result.missing:
        result.missing.append("Confirm the official checks listed above with the scholarship provider")

    if failures:
        result.status = "ineligible"
        result.reasons = failures + result.reasons
        result.checks.append(("Overall profile match", "not_met"))
    elif result.missing or needs_review:
        result.status = "potential"
        result.checks.append(("Overall profile match", "needs_review"))
    else:
        result.status = "eligible"
        result.reasons.append("The profile details provided match the catalogued eligibility criteria.")
        result.checks.append(("Overall profile match", "met"))
    return result


def evaluate_all(profile, scholarships):
    return [evaluate_scholarship(profile, scholarship) for scholarship in scholarships]
