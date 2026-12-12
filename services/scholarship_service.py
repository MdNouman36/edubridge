import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from flask import current_app

from extensions import db
from models import CatalogSyncState, Scholarship


CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "scholarships.json"
OFFICIAL_HOSTS = {
    "scholarships.gov.in", "www.scholarships.gov.in",
    "ssp.postmatric.karnataka.gov.in", "ssp.karnataka.gov.in",
}


def _official_https_url(value):
    parsed = urlparse(value or "")
    if parsed.scheme != "https" or parsed.hostname not in OFFICIAL_HOSTS:
        raise ValueError(f"Catalog URL is not an approved official portal URL: {value!r}")
    return value


def _record_values(record):
    if not isinstance(record, dict):
        raise ValueError("Each scholarship catalog record must be a JSON object.")
    for field in ("name", "provider", "description", "official_url", "information_url", "eligibility_criteria"):
        if field not in record:
            raise ValueError(f"Scholarship catalog record is missing required field: {field}.")
    for field in ("name", "provider", "description", "official_url", "information_url"):
        if not isinstance(record[field], str) or not record[field].strip():
            raise ValueError(f"Scholarship catalog field {field} must be a non-empty string.")
    if not isinstance(record["eligibility_criteria"], dict):
        raise ValueError("Scholarship eligibility_criteria must be a JSON object.")
    for field in ("required_documents", "education_levels", "states", "categories"):
        value = record.get(field, [])
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"Scholarship catalog field {field} must be a list of strings.")
    if not isinstance(record.get("information_verified"), bool):
        raise ValueError("Scholarship information_verified must be true or false.")
    if not isinstance(record.get("active", True), bool):
        raise ValueError("Scholarship active must be true or false.")
    if not record.get("source_checked_at"):
        raise ValueError("Scholarship catalog record must include source_checked_at.")

    values = {key: value for key, value in record.items() if key in {
        "name", "provider", "description", "benefits", "official_url", "information_url",
        "eligibility_criteria", "required_documents", "education_levels", "states", "categories",
        "scholarship_type", "income_limit", "information_verified", "active",
    }}
    values["official_url"] = _official_https_url(values.get("official_url"))
    values["information_url"] = _official_https_url(values.get("information_url"))
    criteria = values.get("eligibility_criteria") or {}
    if criteria.get("current_listing_url"):
        _official_https_url(criteria["current_listing_url"])
    deadline = record.get("deadline")
    values["deadline"] = date.fromisoformat(deadline) if deadline else None
    checked = record.get("source_checked_at")
    values["source_checked_at"] = date.fromisoformat(checked) if checked else None
    return values


def sync_catalog():
    """Idempotently load official-source records from JSON into SQLite."""
    attempted_at = datetime.now(timezone.utc)
    try:
        state = db.session.get(CatalogSyncState, 1)
        if state is None:
            state = CatalogSyncState(id=1)
            db.session.add(state)
        state.last_attempt_at = attempted_at
        state.last_status = "running"
        state.error_code = None
        db.session.commit()

        with CATALOG_PATH.open(encoding="utf-8") as source_file:
            records = json.load(source_file)
        if not isinstance(records, list):
            raise ValueError("The scholarship catalog must be a JSON list.")

        seen = set()
        for record in records:
            values = _record_values(record)
            key = (values["provider"], values["name"])
            if key in seen:
                raise ValueError(f"Duplicate scholarship in catalog: {values['name']}")
            seen.add(key)
            source_key = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
            scholarship = Scholarship.query.filter_by(provider=key[0], name=key[1]).first()
            if scholarship is None:
                scholarship = Scholarship.query.filter_by(catalog_source_key=source_key).first()
            if scholarship is None:
                scholarship = Scholarship(**values, catalog_source_key=source_key)
                db.session.add(scholarship)
            elif scholarship.admin_managed:
                # Admin edits and deactivations are intentional database overrides.
                # Keep the stable source key so catalog sync cannot recreate a renamed row.
                if not scholarship.catalog_source_key:
                    scholarship.catalog_source_key = source_key
                continue
            else:
                for field, value in values.items():
                    setattr(scholarship, field, value)
                scholarship.catalog_source_key = source_key

        state = db.session.get(CatalogSyncState, 1)
        state.last_attempt_at = attempted_at
        state.last_success_at = datetime.now(timezone.utc)
        state.last_status = "success"
        state.record_count = len(records)
        state.error_code = None
        db.session.commit()
    except Exception as error:
        db.session.rollback()
        try:
            state = db.session.get(CatalogSyncState, 1)
            if state is None:
                state = CatalogSyncState(id=1)
                db.session.add(state)
            state.last_attempt_at = attempted_at
            state.last_status = "failure"
            state.error_code = type(error).__name__[:80]
            db.session.commit()
        except Exception as status_error:
            db.session.rollback()
            current_app.logger.error(
                "Catalog sync status could not be persisted (exception=%s).",
                type(status_error).__name__,
            )
        current_app.logger.error(
            "Scholarship catalog synchronization failed (exception=%s).",
            type(error).__name__,
        )
        raise
    current_app.logger.info("Synchronized %s official scholarship records", len(records))


def list_scholarships(
    *, query="", education_level="", state="", category="", scholarship_type="",
    family_income=None, income_fit=False, deadline_window="", today=None,
):
    today = today or date.today()
    scholarships = Scholarship.query.filter_by(active=True).order_by(
        Scholarship.deadline.is_(None), Scholarship.deadline, Scholarship.name
    ).all()
    normalized_query = (query or "").strip().casefold()
    results = []
    for scholarship in scholarships:
        if normalized_query and normalized_query not in " ".join((
            scholarship.name, scholarship.provider, scholarship.description,
            scholarship.scholarship_type or "",
        )).casefold():
            continue
        if education_level and "Any" not in (scholarship.education_levels or []) and education_level not in (scholarship.education_levels or []):
            continue
        if state and scholarship.states and state not in scholarship.states:
            continue
        if category and "Any" not in (scholarship.categories or []) and category not in (scholarship.categories or []):
            continue
        if scholarship_type and scholarship_type != scholarship.scholarship_type:
            continue
        if income_fit and family_income is not None:
            if scholarship.income_limit is None or family_income > scholarship.income_limit:
                continue
        if deadline_window == "open" and scholarship.deadline and scholarship.deadline < today:
            continue
        if deadline_window in {"30", "60", "90"}:
            if scholarship.deadline is None:
                continue
            if scholarship.deadline < today or scholarship.deadline > today + timedelta(days=int(deadline_window)):
                continue
        results.append(scholarship)
    return results
