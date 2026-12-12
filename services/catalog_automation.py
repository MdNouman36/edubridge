"""Change-detected, review-first synchronization for official catalog sources."""

from datetime import date, datetime, timezone
import hashlib
import json
from urllib.parse import urlparse

from flask import current_app

from extensions import db
from models import (
    CatalogSyncRun,
    Scholarship,
    ScholarshipChangeProposal,
    ScholarshipSourceRecord,
)
from services.catalog_connectors import (
    SOURCE_REGISTRY,
    CatalogSourceError,
    fetch_source_candidates,
    normalize_identity_text,
    validate_application_url_for_source,
    validate_official_catalog_url,
)


HASH_FIELDS = (
    "source_id", "external_scheme_id", "identity_kind", "name", "provider",
    "source_url", "specification_url", "faq_url", "application_window",
    "verification_windows", "parse_warnings",
)


def _json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def candidate_content_hash(candidate):
    """Hash only normalized source facts; fetch timestamps and HTML are excluded."""
    payload = {field: _json_value(candidate.get(field)) for field in HASH_FIELDS}
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _validate_candidate(candidate, source_id):
    if not isinstance(candidate, dict) or candidate.get("source_id") != source_id:
        raise ValueError("invalid_candidate")
    external_id = candidate.get("external_scheme_id")
    name = candidate.get("name")
    provider = candidate.get("provider")
    if not isinstance(external_id, str) or not external_id.strip() or len(external_id) > 600:
        raise ValueError("invalid_external_id")
    if not isinstance(name, str) or not name.strip() or len(name) > 240:
        raise ValueError("invalid_name")
    if not isinstance(provider, str) or not provider.strip() or len(provider) > 200:
        raise ValueError("invalid_provider")
    if any(ord(character) < 32 for character in name + provider):
        raise ValueError("invalid_text_control")
    source_definition = SOURCE_REGISTRY[source_id]
    identity_kind = candidate.get("identity_kind")
    if source_definition.kind == "nsp":
        valid_identity = identity_kind in {
            "official_spec_path_and_title",
            "derived_title",
        } and (external_id.startswith("spec:") or external_id.startswith("title:"))
    else:
        valid_identity = identity_kind == "official_data_scheme_id" and external_id.isdigit()
    if not valid_identity:
        raise ValueError("invalid_identity")
    source_url = candidate.get("source_url")
    if not isinstance(source_url, str):
        raise ValueError("invalid_source_url")
    if source_url != source_definition.url:
        raise ValueError("unregistered_source_url")
    validate_official_catalog_url(source_url)

    for field in ("specification_url", "faq_url"):
        value = candidate.get(field)
        if value is not None:
            if not isinstance(value, str):
                raise ValueError(f"invalid_{field}")
            validate_official_catalog_url(value)
            parsed_link = urlparse(value)
            allowed_hosts = (
                {"scholarships.gov.in", "www.scholarships.gov.in"}
                if source_definition.kind == "nsp"
                else {"ssp.karnataka.gov.in"}
            )
            if (
                parsed_link.hostname not in allowed_hosts
                or parsed_link.username is not None
                or parsed_link.password is not None
                or parsed_link.port not in (None, 443)
            ):
                raise ValueError(f"unapproved_{field}")
    if candidate.get("official_url") is not None:
        # The current connectors never discover an application link. This
        # guard prevents future parser changes from silently trusting one.
        validate_application_url_for_source(source_id, candidate["official_url"])

    window = candidate.get("application_window")
    if not isinstance(window, dict):
        raise ValueError("invalid_application_window")
    for date_field in ("scheme_open_from", "student_deadline"):
        date_value = window.get(date_field)
        if date_value is not None:
            date.fromisoformat(date_value)
    if window.get("student_deadline_state") not in {None, "open_till", "closed_on"}:
        raise ValueError("invalid_deadline_state")
    if not isinstance(window.get("student_deadline_qualifier"), (str, type(None))):
        raise ValueError("invalid_deadline_qualifier")
    verification_windows = candidate.get("verification_windows", [])
    if not isinstance(verification_windows, list):
        raise ValueError("invalid_verification_windows")
    for verification in verification_windows:
        if not isinstance(verification, dict):
            raise ValueError("invalid_verification_window")
        if not isinstance(verification.get("label"), str) or not isinstance(verification.get("state"), str):
            raise ValueError("invalid_verification_window")
        verification_date = verification.get("date")
        if verification_date is not None:
            date.fromisoformat(verification_date)
    return _json_value(candidate)


def _find_related_scholarships(candidate):
    name_key = normalize_identity_text(candidate["name"])
    provider_key = normalize_identity_text(candidate["provider"])
    exact = []
    same_name = []
    for scholarship in Scholarship.query.order_by(Scholarship.id).all():
        if normalize_identity_text(scholarship.name) != name_key:
            continue
        same_name.append(scholarship)
        if normalize_identity_text(scholarship.provider) == provider_key:
            exact.append(scholarship)
    if len(exact) == 1:
        return exact[0], []
    return None, [item.id for item in same_name]


def _find_pending_duplicate_proposals(candidate, source_record_id):
    name_key = normalize_identity_text(candidate["name"])
    matches = []
    for proposal in ScholarshipChangeProposal.query.filter_by(status="pending").all():
        if proposal.source_record_id == source_record_id:
            continue
        prior = proposal.proposed_data or {}
        if normalize_identity_text(prior.get("name", "")) != name_key:
            continue
        matches.append(proposal.id)
    return matches


def _field_diff(before, after):
    keys = sorted(set(before or {}) | set(after or {}))
    return {
        key: {"before": (before or {}).get(key), "after": (after or {}).get(key)}
        for key in keys
        if (before or {}).get(key) != (after or {}).get(key)
    }


def _find_existing_proposal(record_id, candidate_hash):
    return ScholarshipChangeProposal.query.filter_by(
        source_record_id=record_id,
        candidate_hash=candidate_hash,
        status="pending",
    ).first()


def _new_proposal(
    run,
    record,
    candidate,
    content_hash,
    prior_data,
    scholarship,
    duplicates,
    duplicate_proposal_ids,
):
    if _find_existing_proposal(record.id, content_hash):
        return False
    proposal_type = "update" if scholarship else "new"
    changes = _field_diff(prior_data, candidate) if prior_data else {"record": {"before": None, "after": candidate}}
    db.session.add(ScholarshipChangeProposal(
        source_record_id=record.id,
        run_id=run.id,
        scholarship_id=scholarship.id if scholarship else None,
        proposal_type=proposal_type,
        status="pending",
        candidate_hash=content_hash,
        proposed_data=candidate,
        changes=changes,
        duplicate_candidate_ids=duplicates,
        duplicate_proposal_ids=duplicate_proposal_ids,
    ))
    return True


def _persist_candidates(run, source_id, candidates, checked_at):
    counts = {
        "discovered_count": len(candidates),
        "new_count": 0,
        "changed_count": 0,
        "unchanged_count": 0,
        "invalid_count": 0,
        "duplicate_count": 0,
        "proposal_count": 0,
    }
    seen = set()
    for raw_candidate in candidates:
        try:
            candidate = _validate_candidate(raw_candidate, source_id)
        except (TypeError, ValueError, OverflowError):
            counts["invalid_count"] += 1
            continue

        identity = (candidate["source_id"], candidate["external_scheme_id"])
        if identity in seen:
            counts["duplicate_count"] += 1
            continue
        seen.add(identity)
        content_hash = candidate_content_hash(candidate)

        record = ScholarshipSourceRecord.query.filter_by(
            source_id=source_id,
            external_scheme_id=candidate["external_scheme_id"],
        ).first()
        if record is None:
            counts["new_count"] += 1
            matched, duplicates = _find_related_scholarships(candidate)
            record = ScholarshipSourceRecord(
                source_id=source_id,
                external_scheme_id=candidate["external_scheme_id"],
                identity_kind=candidate.get("identity_kind") or "unknown",
                scholarship_id=matched.id if matched else None,
                source_url=candidate["source_url"],
                specification_url=candidate.get("specification_url"),
                faq_url=candidate.get("faq_url"),
                content_hash=content_hash,
                observed_data=candidate,
                first_seen_at=checked_at,
                last_seen_at=checked_at,
                last_checked_at=checked_at,
            )
            db.session.add(record)
            db.session.flush()
            duplicate_proposals = _find_pending_duplicate_proposals(
                candidate, record.id
            )
            if _new_proposal(
                run,
                record,
                candidate,
                content_hash,
                None,
                matched,
                duplicates,
                duplicate_proposals,
            ):
                counts["proposal_count"] += 1
            continue

        prior_hash = record.content_hash
        prior_data = record.observed_data or {}
        record.last_seen_at = checked_at
        record.last_checked_at = checked_at
        record.source_url = candidate["source_url"]
        record.specification_url = candidate.get("specification_url")
        record.faq_url = candidate.get("faq_url")
        record.identity_kind = candidate.get("identity_kind") or record.identity_kind

        if not record.scholarship_id:
            matched, duplicates = _find_related_scholarships(candidate)
            if matched:
                record.scholarship_id = matched.id
            else:
                duplicates = [item for item in duplicates if item is not None]
        else:
            duplicates = []

        if prior_hash == content_hash:
            counts["unchanged_count"] += 1
            continue

        counts["changed_count"] += 1
        record.content_hash = content_hash
        record.observed_data = candidate
        linked = Scholarship.query.get(record.scholarship_id) if record.scholarship_id else None
        duplicate_proposals = _find_pending_duplicate_proposals(
            candidate, record.id
        )
        if _new_proposal(
            run,
            record,
            candidate,
            content_hash,
            prior_data,
            linked,
            duplicates,
            duplicate_proposals,
        ):
            counts["proposal_count"] += 1
    return counts


def _preview_counts(source_id, candidates):
    """Calculate dry-run counts without changing source records or proposals."""
    counts = {
        "discovered_count": len(candidates),
        "new_count": 0,
        "changed_count": 0,
        "unchanged_count": 0,
        "invalid_count": 0,
        "duplicate_count": 0,
        "proposal_count": 0,
    }
    seen = set()
    for raw_candidate in candidates:
        try:
            candidate = _validate_candidate(raw_candidate, source_id)
        except (TypeError, ValueError, OverflowError):
            counts["invalid_count"] += 1
            continue
        key = (source_id, candidate["external_scheme_id"])
        if key in seen:
            counts["duplicate_count"] += 1
            continue
        seen.add(key)
        record = ScholarshipSourceRecord.query.filter_by(
            source_id=source_id,
            external_scheme_id=candidate["external_scheme_id"],
        ).first()
        if record is None:
            counts["new_count"] += 1
            counts["proposal_count"] += 1
        elif record.content_hash == candidate_content_hash(candidate):
            counts["unchanged_count"] += 1
        else:
            counts["changed_count"] += 1
            counts["proposal_count"] += 1
    return counts


def run_catalog_sync(source_id, *, dry_run=False):
    """Fetch a registered source and persist only provenance/proposals.

    Scholarship rows are changed only by an allowlisted admin review action.
    Dry runs write a run-history row but do not change source records/proposals.
    """
    if source_id not in SOURCE_REGISTRY:
        raise ValueError("Unknown scholarship source.")

    run = CatalogSyncRun(
        source_id=source_id,
        run_type="dry_run" if dry_run else "sync",
        status="running",
        started_at=datetime.now(timezone.utc),
    )
    db.session.add(run)
    db.session.commit()
    run_id = run.id
    checked_at = datetime.now(timezone.utc)
    try:
        candidates, http_status = fetch_source_candidates(source_id)
        run = db.session.get(CatalogSyncRun, run_id)
        run.http_status = http_status
        counts = (
            _preview_counts(source_id, candidates)
            if dry_run
            else _persist_candidates(run, source_id, candidates, checked_at)
        )
        for key, value in counts.items():
            setattr(run, key, value)
        run.status = "success"
        run.error_code = None
        run.finished_at = datetime.now(timezone.utc)
        db.session.commit()
        return {
            "run_id": run_id,
            "source_id": source_id,
            "status": "success",
            "dry_run": bool(dry_run),
            **counts,
        }
    except Exception as error:
        safe_code = error.code if isinstance(error, CatalogSourceError) else type(error).__name__
        http_status = error.http_status if isinstance(error, CatalogSourceError) else None
        db.session.rollback()
        run = db.session.get(CatalogSyncRun, run_id)
        if run is not None:
            run.status = "failure"
            run.error_code = str(safe_code)[:80]
            run.http_status = http_status
            run.finished_at = datetime.now(timezone.utc)
            db.session.commit()
        current_app.logger.error(
            "Official scholarship source sync failed (source=%s, exception=%s).",
            source_id,
            type(error).__name__,
        )
        return {
            "run_id": run_id,
            "source_id": source_id,
            "status": "failure",
            "dry_run": bool(dry_run),
            "error_code": str(safe_code)[:80],
        }
