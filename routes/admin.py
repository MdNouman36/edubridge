"""Allowlist-protected college administration routes."""

import json
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import func, or_

from extensions import db
from models import (
    AdminAuditEvent,
    CatalogSyncRun,
    SavedScholarship,
    Scholarship,
    ScholarshipApplication,
    ScholarshipChangeProposal,
    ScholarshipSourceRecord,
    StudentProfile,
    User,
)
from routes.auth import csrf_valid, login_required
from services.admin_auth import is_admin_user, normalize_admin_emails
from services.admin_audit import (
    account_status_snapshot,
    diff_snapshots,
    record_admin_event,
    scholarship_event,
    scholarship_snapshot,
)
from services.admin_analytics import collect_analytics
from services.admin_health import collect_system_health, run_sqlite_integrity_check, test_gemini_connection
from services.catalog_connectors import (
    SOURCE_REGISTRY,
    normalize_identity_text,
    validate_application_url_for_source,
    validate_official_catalog_url,
)
from services.eligibility import profile_completion
from services.scholarship_service import _official_https_url


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")
MAX_DESCRIPTION_LENGTH = 10000
MAX_LIST_LENGTH = 4000
MAX_CRITERIA_LENGTH = 8000


def admin_required(view):
    """Require the existing signed-in session and a server-configured email allowlist."""
    @wraps(view)
    def guarded(*args, **kwargs):
        if not is_admin_user(g.current_user, current_app.config.get("ADMIN_EMAILS", ())):
            abort(403)
        return view(*args, **kwargs)

    return login_required(guarded)


def _csrf_or_redirect(endpoint, **values):
    if csrf_valid():
        return None
    flash("Your form session could not be verified. Reload the page and try again.", "error")
    return redirect(url_for(endpoint, **values))


def _serialized(value):
    return json.dumps(value if value is not None else {}, ensure_ascii=False, indent=2)


def _form_data(scholarship=None):
    return {
        "name": scholarship.name if scholarship else "",
        "provider": scholarship.provider if scholarship else "",
        "description": scholarship.description if scholarship else "",
        "benefits": scholarship.benefits or "" if scholarship else "",
        "official_url": scholarship.official_url if scholarship else "",
        "information_url": scholarship.information_url or "" if scholarship else "",
        "eligibility_criteria": _serialized(scholarship.eligibility_criteria) if scholarship else "{}",
        "required_documents": _serialized(scholarship.required_documents) if scholarship else "[]",
        "education_levels": _serialized(scholarship.education_levels) if scholarship else "[]",
        "states": _serialized(scholarship.states) if scholarship else "[]",
        "categories": _serialized(scholarship.categories) if scholarship else "[]",
        "scholarship_type": scholarship.scholarship_type or "" if scholarship else "",
        "income_limit": str(scholarship.income_limit) if scholarship and scholarship.income_limit is not None else "",
        "deadline": scholarship.deadline.isoformat() if scholarship and scholarship.deadline else "",
        "source_checked_at": scholarship.source_checked_at.isoformat() if scholarship and scholarship.source_checked_at else "",
        "information_verified": bool(scholarship and scholarship.information_verified),
        "active": True if scholarship is None else bool(scholarship.active),
    }


def _parse_json_field(field, expected_type, errors):
    raw = request.form.get(field, "").strip()
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        errors[field] = "Enter valid JSON for this field."
        return [] if expected_type is list else {}
    if not isinstance(value, expected_type):
        label = "an array" if expected_type is list else "an object"
        errors[field] = f"Enter a JSON {label}."
        return [] if expected_type is list else {}
    if expected_type is list and any(not isinstance(item, str) for item in value):
        errors[field] = "Use a JSON array containing text values only."
        return []
    return value


def _validate_criteria(criteria, errors):
    list_fields = (
        "categories", "genders", "education_levels", "states", "course_keywords",
        "fresh_academic_years", "additional_checks", "required_confirmations",
    )
    for field in list_fields:
        value = criteria.get(field)
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(item, str) for item in value)
        ):
            errors["eligibility_criteria"] = f"The {field} criterion must be an array of text values."
            return

    integer_ranges = {
        "max_family_income": (0, 100_000_000),
        "min_age": (0, 120),
        "max_age": (0, 120),
        "disability_min_percent": (0, 100),
    }
    for field, (minimum, maximum) in integer_ranges.items():
        value = criteria.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            errors["eligibility_criteria"] = f"The {field} criterion must be a whole number from {minimum} to {maximum}."
            return

    float_ranges = {"min_marks_percent": (0, 100), "min_cgpa": (0, 10)}
    for field, (minimum, maximum) in float_ranges.items():
        value = criteria.get(field)
        if value is None:
            continue
        try:
            valid = not isinstance(value, bool) and minimum <= float(value) <= maximum
        except (TypeError, ValueError):
            valid = False
        if not valid:
            errors["eligibility_criteria"] = f"The {field} criterion must be a number from {minimum} to {maximum}."
            return

    if "renewals_allowed" in criteria and not isinstance(criteria["renewals_allowed"], bool):
        errors["eligibility_criteria"] = "The renewals_allowed criterion must be true or false."
        return
    for field in ("summary", "guideline_version", "verification_note"):
        value = criteria.get(field)
        if value is not None and not isinstance(value, str):
            errors["eligibility_criteria"] = f"The {field} criterion must be text."
            return


def _synchronize_discovery_rules(criteria, discovery_fields, errors):
    """Keep Explorer filters and the eligibility engine's matching rules aligned."""
    for field, discovery_values in discovery_fields.items():
        rule_values = criteria.get(field)
        if rule_values is None:
            rule_values = []
        if discovery_values and rule_values:
            discovery_set = {item.strip().casefold() for item in discovery_values}
            rule_set = {item.strip().casefold() for item in rule_values}
            if discovery_set != rule_set:
                errors["eligibility_criteria"] = (
                    f"The {field} values in the JSON criteria must match the corresponding discovery filter."
                )
                return
        elif discovery_values:
            criteria[field] = list(discovery_values)
        elif rule_values:
            discovery_fields[field] = list(rule_values)


def _parse_scholarship_form():
    form = {key: request.form.get(key, "").strip() for key in (
        "name", "provider", "description", "benefits", "official_url", "information_url",
        "scholarship_type", "income_limit", "deadline", "source_checked_at",
        "eligibility_criteria", "required_documents", "education_levels", "states", "categories",
    )}
    form["information_verified"] = request.form.get("information_verified") == "on"
    form["active"] = request.form.get("active") == "on"
    errors = {}

    required_limits = {"name": 240, "provider": 200, "official_url": 2048}
    optional_limits = {"benefits": 500, "information_url": 2048, "scholarship_type": 80}
    for field, limit in required_limits.items():
        if not form[field]:
            errors[field] = "This field is required."
        elif len(form[field]) > limit:
            errors[field] = f"Use {limit} characters or fewer."
    for field, limit in optional_limits.items():
        if len(form[field]) > limit:
            errors[field] = f"Use {limit} characters or fewer."
    if not form["description"]:
        errors["description"] = "Add a short description."
    elif len(form["description"]) > MAX_DESCRIPTION_LENGTH:
        errors["description"] = f"Use {MAX_DESCRIPTION_LENGTH} characters or fewer."

    try:
        _official_https_url(form["official_url"])
    except ValueError:
        errors["official_url"] = "Use an HTTPS application link on an approved official scholarship portal."
    if form["information_url"]:
        try:
            _official_https_url(form["information_url"])
        except ValueError:
            errors["information_url"] = "Use an HTTPS information link on an approved official scholarship portal."

    criteria = _parse_json_field("eligibility_criteria", dict, errors)
    _validate_criteria(criteria, errors)
    if len(form["eligibility_criteria"]) > MAX_CRITERIA_LENGTH:
        errors["eligibility_criteria"] = f"Keep eligibility criteria under {MAX_CRITERIA_LENGTH} characters."
    if criteria.get("current_listing_url"):
        try:
            _official_https_url(criteria["current_listing_url"])
        except (ValueError, TypeError):
            errors["eligibility_criteria"] = "The current_listing_url must use an approved official HTTPS portal."
    documents = _parse_json_field("required_documents", list, errors)
    education_levels = _parse_json_field("education_levels", list, errors)
    states = _parse_json_field("states", list, errors)
    categories = _parse_json_field("categories", list, errors)
    discovery_fields = {
        "education_levels": education_levels,
        "states": states,
        "categories": categories,
    }
    if "eligibility_criteria" not in errors:
        _synchronize_discovery_rules(criteria, discovery_fields, errors)
    education_levels = discovery_fields["education_levels"]
    states = discovery_fields["states"]
    categories = discovery_fields["categories"]
    for field, value in (
        ("required_documents", documents), ("education_levels", education_levels),
        ("states", states), ("categories", categories),
    ):
        if len(json.dumps(value, ensure_ascii=False)) > MAX_LIST_LENGTH:
            errors[field] = f"Keep this JSON field under {MAX_LIST_LENGTH} characters."

    income_limit = None
    if form["income_limit"]:
        try:
            income_limit = int(form["income_limit"].replace(",", ""))
            if not 0 <= income_limit <= 100_000_000:
                raise ValueError
        except ValueError:
            errors["income_limit"] = "Enter an income limit from ₹0 to ₹10 crore."
    criteria_income = criteria.get("max_family_income")
    if criteria_income is not None and income_limit is not None and criteria_income != income_limit:
        errors["income_limit"] = "Keep the Explorer income limit and eligibility criteria limit identical."
    elif criteria_income is not None and income_limit is None:
        income_limit = criteria_income
    elif income_limit is not None and criteria_income is None:
        criteria["max_family_income"] = income_limit

    dates = {}
    for field in ("deadline", "source_checked_at"):
        raw = form[field]
        if not raw and field == "source_checked_at":
            errors[field] = "Record when the official source was last checked."
            dates[field] = None
            continue
        try:
            dates[field] = date.fromisoformat(raw) if raw else None
        except ValueError:
            errors[field] = "Enter a valid date."
            dates[field] = None

    values = {
        "name": form["name"],
        "provider": form["provider"],
        "description": form["description"],
        "benefits": form["benefits"] or None,
        "official_url": form["official_url"],
        "information_url": form["information_url"] or None,
        "eligibility_criteria": criteria,
        "required_documents": documents,
        "education_levels": education_levels,
        "states": states,
        "categories": categories,
        "scholarship_type": form["scholarship_type"] or None,
        "income_limit": income_limit,
        "deadline": dates["deadline"],
        "source_checked_at": dates["source_checked_at"],
        "information_verified": form["information_verified"],
        "active": form["active"],
        "admin_managed": True,
    }
    return form, values, errors


def _render_form(*, scholarship=None, form_data=None, errors=None, status=200):
    return render_template(
        "admin/scholarship_form.html",
        scholarship=scholarship,
        form_data=form_data or _form_data(scholarship),
        errors=errors or {},
    ), status


@admin_bp.get("")
@admin_bp.get("/")
@admin_required
def dashboard():
    admin_emails = normalize_admin_emails(current_app.config.get("ADMIN_EMAILS", ()))
    student_query = User.query
    if admin_emails:
        student_query = student_query.filter(~func.lower(User.email).in_(admin_emails))

    today = date.today()
    upcoming = Scholarship.query.filter(
        Scholarship.active.is_(True),
        Scholarship.deadline.isnot(None),
        Scholarship.deadline >= today,
    ).order_by(Scholarship.deadline, Scholarship.name).all()
    recent_additions = Scholarship.query.order_by(
        Scholarship.created_at.desc(), Scholarship.id.desc()
    ).limit(6).all()
    recent_activity = AdminAuditEvent.query.order_by(
        AdminAuditEvent.created_at.desc(), AdminAuditEvent.id.desc()
    ).limit(6).all()
    return render_template(
        "admin/dashboard.html",
        student_count=student_query.count(),
        scholarship_count=Scholarship.query.count(),
        active_count=Scholarship.query.filter_by(active=True).count(),
        upcoming_count=len(upcoming),
        upcoming_deadlines=upcoming[:5],
        recent_additions=recent_additions,
        recent_activity=recent_activity,
    )


def _related_catalog_rows(candidate):
    name_key = normalize_identity_text(candidate.get("name", ""))
    if not name_key:
        return []
    return [
        scholarship
        for scholarship in Scholarship.query.order_by(Scholarship.name).all()
        if normalize_identity_text(scholarship.name) == name_key
    ]


def _student_accounts_query():
    query = User.query
    admin_emails = normalize_admin_emails(current_app.config.get("ADMIN_EMAILS", ()))
    if admin_emails:
        query = query.filter(~func.lower(User.email).in_(admin_emails))
    return query


def _pagination(query, page, per_page=25):
    total = query.count()
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(max(page, 1), pages)
    rows = query.order_by(User.created_at.desc(), User.id.desc()).offset(
        (page - 1) * per_page
    ).limit(per_page).all()
    return rows, {"page": page, "pages": pages, "total": total, "per_page": per_page}


@admin_bp.get("/users")
@admin_required
def users():
    query_text = request.args.get("q", "").strip()[:100]
    status = request.args.get("status", "all").strip()
    if status not in {"all", "active", "suspended"}:
        status = "all"
    query = _student_accounts_query()
    if query_text:
        escaped_query = query_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_query}%"
        query = query.filter(or_(User.name.ilike(pattern, escape="\\"), User.email.ilike(pattern, escape="\\")))
    if status == "active":
        query = query.filter(User.is_suspended.is_(False))
    elif status == "suspended":
        query = query.filter(User.is_suspended.is_(True))
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    rows, pagination = _pagination(query, page)
    completion_by_id = {}
    for user in rows:
        completion_by_id[user.id] = profile_completion(user.profile, user.name)[0]
    return render_template(
        "admin/users.html",
        users=rows,
        completion_by_id=completion_by_id,
        filters={"q": query_text, "status": status},
        pagination=pagination,
    )


@admin_bp.get("/users/<int:user_id>")
@admin_required
def user_detail(user_id):
    if user_id == g.current_user.id:
        abort(404)
    user = _student_accounts_query().filter_by(id=user_id).first_or_404()
    profile = user.profile
    completion, missing = profile_completion(profile, user.name)
    education = {
        "Education level": getattr(profile, "education_level", None),
        "Course": getattr(profile, "course", None),
        "Academic year": getattr(profile, "academic_year", None),
        "Institution": getattr(profile, "institution", None),
        "State": getattr(profile, "state", None),
    }
    return render_template(
        "admin/user_detail.html",
        user=user,
        education=education,
        completion=completion,
        missing_count=len(missing),
    )


@admin_bp.post("/users/<int:user_id>/suspension")
@admin_required
def set_user_suspension(user_id):
    invalid = _csrf_or_redirect("admin.users")
    if invalid:
        return invalid
    if user_id == g.current_user.id:
        abort(400, description="Administrators cannot suspend their own account.")
    user = _student_accounts_query().filter_by(id=user_id).first_or_404()
    requested = request.form.get("suspended")
    if requested not in {"true", "false"}:
        flash("Choose a valid account access status.", "error")
        return redirect(url_for("admin.user_detail", user_id=user.id))
    new_value = requested == "true"
    before = account_status_snapshot(user)
    if bool(user.is_suspended) == new_value:
        flash("The account already has that access status.", "info")
        return redirect(url_for("admin.user_detail", user_id=user.id))
    user.is_suspended = new_value
    action = "account.suspend" if new_value else "account.reactivate"
    record_admin_event(
        action,
        "user",
        user.id,
        diff_snapshots(before, account_status_snapshot(user)),
    )
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.error("Admin account status update failed (exception=database_error).")
        flash("We could not update account access. Please try again.", "error")
        return redirect(url_for("admin.user_detail", user_id=user.id))
    flash("Account suspended." if new_value else "Account reactivated.", "success")
    return redirect(url_for("admin.user_detail", user_id=user.id))


@admin_bp.get("/analytics")
@admin_required
def analytics():
    today = date.today()
    try:
        end_date = date.fromisoformat(request.args.get("end", today.isoformat()))
        start_date = date.fromisoformat(request.args.get("start", (today - timedelta(days=29)).isoformat()))
    except ValueError:
        abort(400, description="Choose valid start and end dates.")
    if start_date > end_date or (end_date - start_date).days > 365:
        abort(400, description="Choose a date range of at most 366 days.")
    metrics = collect_analytics(start_date, end_date)
    return render_template("admin/analytics.html", metrics=metrics)


@admin_bp.get("/activity")
@admin_required
def activity():
    action = request.args.get("action", "").strip()[:100]
    start_text = request.args.get("start", "").strip()
    end_text = request.args.get("end", "").strip()
    query = AdminAuditEvent.query
    if action:
        query = query.filter(AdminAuditEvent.action == action)
    try:
        if start_text:
            query = query.filter(AdminAuditEvent.created_at >= date.fromisoformat(start_text))
        if end_text:
            query = query.filter(AdminAuditEvent.created_at < date.fromisoformat(end_text) + timedelta(days=1))
    except ValueError:
        abort(400, description="Choose valid audit log dates.")
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    total = query.count()
    per_page = 25
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    events = query.order_by(AdminAuditEvent.created_at.desc(), AdminAuditEvent.id.desc()).offset(
        (page - 1) * per_page
    ).limit(per_page).all()
    return render_template(
        "admin/activity.html",
        events=events,
        filters={"action": action, "start": start_text, "end": end_text},
        pagination={"page": page, "pages": pages, "total": total},
    )


@admin_bp.get("/security")
@admin_required
def security():
    configured_admins = normalize_admin_emails(current_app.config.get("ADMIN_EMAILS", ()))
    return render_template(
        "admin/security.html",
        allowlist_configured=bool(configured_admins),
        allowlist_count=len(configured_admins),
        oauth_configured=bool(current_app.config.get("GOOGLE_CLIENT_ID") and current_app.config.get("GOOGLE_CLIENT_SECRET")),
        current_account_is_admin=is_admin_user(g.current_user, configured_admins),
    )


@admin_bp.get("/health")
@admin_required
def health():
    return render_template(
        "admin/health.html",
        health=collect_system_health(),
        integrity_result=session.pop("admin_integrity_check", None),
        gemini_result=session.pop("admin_gemini_check", None),
    )


@admin_bp.post("/health/integrity-check")
@admin_required
def health_integrity_check():
    if not csrf_valid():
        flash("Your form session could not be verified. Reload the page and try again.", "error")
        return redirect(url_for("admin.health"))
    try:
        result = run_sqlite_integrity_check()
        session["admin_integrity_check"] = result
        flash("SQLite integrity check passed." if result["status"] == "ok" else "SQLite integrity check needs operator review.", "success" if result["status"] == "ok" else "error")
    except Exception as error:
        current_app.logger.error("Admin SQLite integrity check failed (exception=%s).", type(error).__name__)
        session["admin_integrity_check"] = {"status": "failed", "foreign_key_errors": None}
        flash("SQLite integrity check could not complete. Check server logs for a safe diagnostic.", "error")
    return redirect(url_for("admin.health"))


@admin_bp.post("/health/gemini-check")
@admin_required
def health_gemini_check():
    if not csrf_valid():
        flash("Your form session could not be verified. Reload the page and try again.", "error")
        return redirect(url_for("admin.health"))
    result = test_gemini_connection(current_app.config)
    session["admin_gemini_check"] = result
    if result["status"] == "available":
        flash("Gemini responded to the connection check.", "success")
    elif result["status"] == "not_configured":
        flash("Gemini is not configured. Add GEMINI_API_KEY and GEMINI_MODEL to the server environment.", "warning")
    else:
        flash("Gemini did not complete the connection check. See the error category below.", "error")
    return redirect(url_for("admin.health"))


@admin_bp.get("/scholarships")
@admin_required
def scholarships():
    query = request.args.get("q", "").strip()[:100]
    status = request.args.get("status", "all").strip()
    verified = request.args.get("verified", "all").strip()
    if status not in {"all", "active", "inactive"}:
        status = "all"
    if verified not in {"all", "verified", "unverified"}:
        verified = "all"

    statement = Scholarship.query
    if query:
        pattern = f"%{query}%"
        statement = statement.filter(or_(
            Scholarship.name.ilike(pattern),
            Scholarship.provider.ilike(pattern),
        ))
    if status == "active":
        statement = statement.filter(Scholarship.active.is_(True))
    elif status == "inactive":
        statement = statement.filter(Scholarship.active.is_(False))
    if verified == "verified":
        statement = statement.filter(Scholarship.information_verified.is_(True))
    elif verified == "unverified":
        statement = statement.filter(Scholarship.information_verified.is_(False))

    rows = statement.order_by(Scholarship.name).all()
    return render_template(
        "admin/scholarships.html",
        scholarships=rows,
        filters={"q": query, "status": status, "verified": verified},
    )


@admin_bp.route("/scholarships/new", methods=["GET", "POST"])
@admin_required
def create_scholarship():
    if request.method == "GET":
        return _render_form()
    if not csrf_valid():
        flash("Your form session could not be verified. Reload the page and try again.", "error")
        return _render_form(form_data=_form_data(), status=400)

    form, values, errors = _parse_scholarship_form()
    if Scholarship.query.filter_by(provider=values["provider"], name=values["name"]).first():
        errors["name"] = "A scholarship with this name and provider already exists. Edit the existing record instead."
    if errors:
        return _render_form(form_data=form, errors=errors, status=400)

    scholarship = Scholarship(**values)
    db.session.add(scholarship)
    db.session.flush()
    scholarship_event("scholarship.create", scholarship)
    db.session.commit()
    flash("Scholarship created in the catalog.", "success")
    return redirect(url_for("admin.scholarships"))


@admin_bp.route("/scholarships/<int:scholarship_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_scholarship(scholarship_id):
    scholarship = db.get_or_404(Scholarship, scholarship_id)
    if request.method == "GET":
        return _render_form(scholarship=scholarship)
    if not csrf_valid():
        flash("Your form session could not be verified. Reload the page and try again.", "error")
        return _render_form(scholarship=scholarship, form_data=_form_data(scholarship), status=400)

    form, values, errors = _parse_scholarship_form()
    duplicate = Scholarship.query.filter(
        Scholarship.id != scholarship.id,
        Scholarship.provider == values["provider"],
        Scholarship.name == values["name"],
    ).first()
    if duplicate:
        errors["name"] = "A scholarship with this name and provider already exists."
    if errors:
        return _render_form(scholarship=scholarship, form_data=form, errors=errors, status=400)

    before = scholarship_snapshot(scholarship)
    for field, value in values.items():
        setattr(scholarship, field, value)
    scholarship_event("scholarship.edit", scholarship, before)
    db.session.commit()
    flash("Scholarship changes saved.", "success")
    return redirect(url_for("admin.scholarships"))


@admin_bp.post("/scholarships/<int:scholarship_id>/status")
@admin_required
def set_scholarship_status(scholarship_id):
    invalid = _csrf_or_redirect("admin.scholarships")
    if invalid:
        return invalid
    scholarship = db.get_or_404(Scholarship, scholarship_id)
    active_value = request.form.get("active")
    if active_value not in {"true", "false"}:
        flash("Choose a valid scholarship status.", "error")
        return redirect(url_for("admin.scholarships"))
    before = scholarship_snapshot(scholarship)
    scholarship.active = active_value == "true"
    scholarship.admin_managed = True
    scholarship_event("scholarship.activate" if scholarship.active else "scholarship.deactivate", scholarship, before)
    db.session.commit()
    flash("Scholarship activated." if scholarship.active else "Scholarship deactivated.", "success")
    return redirect(url_for("admin.scholarships"))


@admin_bp.post("/scholarships/<int:scholarship_id>/delete")
@admin_required
def delete_scholarship(scholarship_id):
    invalid = _csrf_or_redirect("admin.scholarships")
    if invalid:
        return invalid
    scholarship = db.get_or_404(Scholarship, scholarship_id)
    saved_count = SavedScholarship.query.filter_by(scholarship_id=scholarship.id).count()
    application_count = ScholarshipApplication.query.filter_by(scholarship_id=scholarship.id).count()

    # Imported catalog rows need a database tombstone so startup sync cannot
    # recreate a removed seed. Referenced entries are always retained.
    if scholarship.catalog_source_key or saved_count or application_count:
        before = scholarship_snapshot(scholarship)
        scholarship.active = False
        scholarship.admin_managed = True
        scholarship_event("scholarship.archive", scholarship, before)
        db.session.commit()
        flash(
            "This scholarship was archived and removed from student discovery. "
            "Its record was retained to preserve catalog history and student links.",
            "info",
        )
        return redirect(url_for("admin.scholarships"))

    before = scholarship_snapshot(scholarship)
    scholarship_id = scholarship.id
    db.session.delete(scholarship)
    record_admin_event(
        "scholarship.delete",
        "scholarship",
        scholarship_id,
        diff_snapshots(before, None),
    )
    db.session.commit()
    flash("Scholarship deleted.", "success")
    return redirect(url_for("admin.scholarships"))


@admin_bp.get("/catalog-review")
@admin_required
def catalog_review():
    pending = ScholarshipChangeProposal.query.filter_by(status="pending").order_by(
        ScholarshipChangeProposal.created_at.asc(),
        ScholarshipChangeProposal.id.asc(),
    ).all()
    runs = CatalogSyncRun.query.order_by(
        CatalogSyncRun.started_at.desc(),
        CatalogSyncRun.id.desc(),
    ).limit(20).all()
    return render_template(
        "admin/catalog_review.html",
        proposals=pending,
        runs=runs,
    )


@admin_bp.get("/catalog-review/<int:proposal_id>")
@admin_required
def catalog_proposal(proposal_id):
    proposal = db.get_or_404(ScholarshipChangeProposal, proposal_id)
    candidate = proposal.proposed_data or {}
    duplicate_scholarships = _related_catalog_rows(candidate)
    linked_scholarship = (
        db.session.get(Scholarship, proposal.scholarship_id)
        if proposal.scholarship_id else None
    )
    if linked_scholarship and all(
        item.id != linked_scholarship.id for item in duplicate_scholarships
    ):
        duplicate_scholarships.append(linked_scholarship)
    duplicate_proposals = []
    if proposal.duplicate_proposal_ids:
        duplicate_proposals = ScholarshipChangeProposal.query.filter(
            ScholarshipChangeProposal.id.in_(proposal.duplicate_proposal_ids),
            ScholarshipChangeProposal.status == "pending",
        ).order_by(ScholarshipChangeProposal.id).all()

    # Only prefill a value explicitly recorded as an application URL or an
    # existing scholarship's application URL. Never substitute the source
    # listing, specification, or FAQ links for an application destination.
    application_url_prefill = None
    possible_application_urls = [candidate.get("official_url")]
    if linked_scholarship:
        possible_application_urls.append(linked_scholarship.official_url)
    for value in possible_application_urls:
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            _official_https_url(value)
            validate_application_url_for_source(
                proposal.source_record.source_id,
                value,
            )
        except (TypeError, ValueError):
            continue
        application_url_prefill = value
        break

    source_definition = SOURCE_REGISTRY.get(proposal.source_record.source_id)
    return render_template(
        "admin/catalog_proposal.html",
        proposal=proposal,
        duplicate_scholarships=duplicate_scholarships,
        duplicate_proposals=duplicate_proposals,
        source_label=source_definition.name if source_definition else proposal.source_record.source_id,
        application_url_prefill=application_url_prefill,
    )


@admin_bp.post("/catalog-review/<int:proposal_id>/<decision>")
@admin_required
def review_catalog_proposal(proposal_id, decision):
    proposal = db.get_or_404(ScholarshipChangeProposal, proposal_id)
    if not csrf_valid():
        flash("Your form session could not be verified. Reload the page and try again.", "error")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
    if proposal.status != "pending":
        flash("This proposal has already been reviewed.", "info")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
    if decision not in {"approve", "reject"}:
        abort(404)

    now = datetime.now(timezone.utc)
    actor = g.current_user
    record = db.session.get(ScholarshipSourceRecord, proposal.source_record_id)
    if record is None:
        abort(409, description="The source record is no longer available.")

    if decision == "reject":
        proposal.status = "rejected"
        proposal.reviewed_at = now
        proposal.reviewed_by_user_id = actor.id
        record_admin_event(
            "catalog.proposal.reject",
            "catalog_proposal",
            proposal.id,
            {"source_id": record.source_id, "external_scheme_id": record.external_scheme_id},
        )
        db.session.commit()
        flash("The source proposal was rejected and the student catalog was not changed.", "success")
        return redirect(url_for("admin.catalog_review"))

    candidate = proposal.proposed_data or {}
    selected_id = request.form.get("scholarship_id", "").strip()
    related = _related_catalog_rows(candidate)
    allowed_ids = set(proposal.duplicate_candidate_ids or [])
    allowed_ids.update(item.id for item in related)
    if proposal.scholarship_id:
        allowed_ids.add(proposal.scholarship_id)
    scholarship = None
    if selected_id:
        try:
            selected_id_int = int(selected_id)
        except ValueError:
            flash("Choose a valid existing scholarship record.", "error")
            return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
        if selected_id_int not in allowed_ids:
            flash("That scholarship was not one of the reviewed duplicate candidates.", "error")
            return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
        scholarship = db.session.get(Scholarship, selected_id_int)
    elif proposal.scholarship_id:
        scholarship = db.session.get(Scholarship, proposal.scholarship_id)

    unresolved_duplicate_proposals = ScholarshipChangeProposal.query.filter(
        ScholarshipChangeProposal.id.in_(proposal.duplicate_proposal_ids or []),
        ScholarshipChangeProposal.status == "pending",
    ).count() if proposal.duplicate_proposal_ids else 0
    if unresolved_duplicate_proposals and scholarship is None:
        flash("Review the linked pending proposal first to avoid creating a duplicate catalog row.", "error")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
    if related and scholarship is None:
        flash("Select the existing record that matches this source entry before approving it.", "error")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
    if scholarship is not None and scholarship.admin_managed:
        flash(
            "This scholarship is admin-managed. The source proposal cannot overwrite it; use the existing manual edit workflow if a change is intended.",
            "error",
        )
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))

    source_url = candidate.get("source_url")
    information_url = candidate.get("specification_url") or source_url
    try:
        _official_https_url(information_url)
        validate_official_catalog_url(information_url)
    except (TypeError, ValueError):
        flash("The proposal has no valid official information link and cannot be approved.", "error")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))

    window = candidate.get("application_window") or {}
    deadline_text = window.get("student_deadline")
    try:
        deadline = date.fromisoformat(deadline_text) if deadline_text else None
    except (TypeError, ValueError):
        flash("The proposed student application deadline is invalid.", "error")
        return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))

    before = scholarship_snapshot(scholarship) if scholarship else None
    if scholarship is None:
        # The source pages do not expose a verified application URL. The admin
        # must provide and confirm an official link; the record remains inactive
        # and unverified until the existing catalog workflow verifies it.
        official_url = request.form.get("official_url", "").strip()
        verified_link_confirmation = request.form.get("confirm_official_url") == "on"
        try:
            _official_https_url(official_url)
            validate_application_url_for_source(record.source_id, official_url)
        except (TypeError, ValueError):
            flash("Enter a valid official HTTPS application URL from the approved portal.", "error")
            return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
        if not verified_link_confirmation:
            flash("Confirm that you checked the application URL on the official source.", "error")
            return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
        if _related_catalog_rows(candidate):
            flash("A matching scholarship appeared during review. Select that record to avoid a duplicate.", "error")
            return redirect(url_for("admin.catalog_proposal", proposal_id=proposal.id))
        scholarship = Scholarship(
            name=candidate["name"],
            provider=candidate["provider"],
            description="",
            benefits=None,
            official_url=official_url,
            information_url=information_url,
            eligibility_criteria={},
            required_documents=[],
            education_levels=[],
            states=[],
            categories=[],
            scholarship_type=None,
            income_limit=None,
            deadline=deadline,
            information_verified=False,
            active=False,
            admin_managed=False,
            source_checked_at=now.date(),
        )
        db.session.add(scholarship)
        db.session.flush()
    else:
        scholarship.name = candidate["name"]
        scholarship.provider = candidate["provider"]
        scholarship.information_url = information_url
        if deadline is not None:
            scholarship.deadline = deadline
        scholarship.source_checked_at = now.date()
        scholarship.information_verified = False
        scholarship.active = False
        # Existing JSON-seeded records must not be reset by the unchanged startup
        # JSON catalog sync after an administrator approves this source change.
        if scholarship.catalog_source_key:
            scholarship.admin_managed = True

    record.scholarship_id = scholarship.id
    proposal.scholarship_id = scholarship.id
    proposal.status = "approved"
    proposal.reviewed_at = now
    proposal.reviewed_by_user_id = actor.id
    scholarship_event("scholarship.source_review.approve", scholarship, before)
    record_admin_event(
        "catalog.proposal.approve",
        "catalog_proposal",
        proposal.id,
        {
            "source_id": record.source_id,
            "external_scheme_id": record.external_scheme_id,
            "scholarship_id": scholarship.id,
            "student_visible": False,
        },
    )
    db.session.commit()
    flash(
        "The proposal was approved. The scholarship remains inactive and unverified until its details are checked.",
        "success",
    )
    return redirect(url_for("admin.catalog_review"))
