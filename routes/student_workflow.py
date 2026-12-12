from datetime import date, datetime, timezone

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from extensions import db
from models import (
    APPLICATION_STATUSES,
    SavedScholarship,
    Scholarship,
    ScholarshipApplication,
    User,
)
from routes.auth import csrf_valid, login_required
from services.application_tracking import ACTIVE_APPLICATION_STATUSES, deadline_summary
from services.eligibility import evaluate_scholarship


student_workflow_bp = Blueprint("student_workflow", __name__)

DATE_FIELDS = {"submission_date", "deadline"}
MAX_NOTES_LENGTH = 4000
MAX_REFERENCE_LENGTH = 160


def _check_csrf():
    if not csrf_valid():
        flash("Your form session expired. Reload the page and try again.", "error")
        return False
    return True


def _parse_optional_date(field_name):
    value = request.form.get(field_name, "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"Enter a valid {field_name.replace('_', ' ')}.")


def _form_values():
    try:
        values = {field: _parse_optional_date(field) for field in DATE_FIELDS}
    except ValueError as error:
        return None, str(error)
    if values["submission_date"] and values["submission_date"] > date.today():
        return None, "Submission date cannot be in the future."
    notes = request.form.get("notes", "").strip()
    reference = request.form.get("application_reference", "").strip()
    if len(notes) > MAX_NOTES_LENGTH:
        return None, f"Notes must be {MAX_NOTES_LENGTH} characters or fewer."
    if len(reference) > MAX_REFERENCE_LENGTH:
        return None, f"Application reference must be {MAX_REFERENCE_LENGTH} characters or fewer."
    return {
        **values,
        "notes": notes or None,
        "application_reference": reference or None,
        "status": request.form.get("status", "Not Started").strip(),
    }, None


def _require_valid_status(status):
    if status not in APPLICATION_STATUSES:
        raise ValueError("Choose one of the listed application statuses.")


def _owned_application(application_id):
    return ScholarshipApplication.query.filter_by(
        id=application_id,
        user_id=g.current_user.id,
    ).first_or_404()


@student_workflow_bp.get("/workspace/saved")
@login_required
def saved():
    rows = SavedScholarship.query.filter_by(user_id=g.current_user.id).join(
        Scholarship, SavedScholarship.scholarship_id == Scholarship.id
    ).order_by(SavedScholarship.created_at.desc()).all()
    results = [
        (row, evaluate_scholarship(g.current_user.profile, row.scholarship))
        for row in rows
    ]
    return render_template("saved.html", results=results)


@student_workflow_bp.post("/workspace/saved/<int:scholarship_id>/save")
@login_required
def save_scholarship(scholarship_id):
    if not _check_csrf():
        return redirect(url_for("workspace.explorer"))
    scholarship = Scholarship.query.filter_by(id=scholarship_id, active=True).first_or_404()
    existing = SavedScholarship.query.filter_by(
        user_id=g.current_user.id,
        scholarship_id=scholarship.id,
    ).first()
    if existing is None:
        db.session.add(SavedScholarship(user_id=g.current_user.id, scholarship_id=scholarship.id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("This scholarship is already in your saved list.", "info")
        else:
            flash("Scholarship saved to your private list.", "success")
    else:
        flash("This scholarship is already in your saved list.", "info")
    if request.form.get("return_to") == "explorer":
        return redirect(url_for("workspace.explorer"))
    return redirect(url_for("student_workflow.scholarship_detail", scholarship_id=scholarship.id))


@student_workflow_bp.post("/workspace/saved/<int:scholarship_id>/remove")
@login_required
def remove_saved_scholarship(scholarship_id):
    if not _check_csrf():
        return redirect(url_for("student_workflow.saved"))
    row = SavedScholarship.query.filter_by(
        user_id=g.current_user.id,
        scholarship_id=scholarship_id,
    ).first()
    if row is not None:
        db.session.delete(row)
        db.session.commit()
        flash("Scholarship removed from your saved list.", "success")
    if request.form.get("return_to") == "explorer":
        return redirect(url_for("workspace.explorer"))
    return redirect(url_for("student_workflow.saved"))


@student_workflow_bp.get("/workspace/scholarships/<int:scholarship_id>")
@login_required
def scholarship_detail(scholarship_id):
    scholarship = Scholarship.query.filter_by(id=scholarship_id).first_or_404()
    saved = SavedScholarship.query.filter_by(
        user_id=g.current_user.id,
        scholarship_id=scholarship.id,
    ).first() is not None
    application = ScholarshipApplication.query.filter_by(
        user_id=g.current_user.id,
        scholarship_id=scholarship.id,
    ).first()
    if not scholarship.active and not saved and application is None:
        abort(404)
    eligibility = evaluate_scholarship(g.current_user.profile, scholarship)
    return render_template(
        "scholarship_detail.html",
        scholarship=scholarship,
        saved=saved,
        application=application,
        eligibility=eligibility,
    )


@student_workflow_bp.route("/workspace/tracker", methods=["GET", "POST"])
@login_required
def tracker():
    if request.method == "POST":
        if not _check_csrf():
            return redirect(url_for("student_workflow.tracker"))
        scholarship_id_raw = request.form.get("scholarship_id", "").strip()
        try:
            scholarship_id = int(scholarship_id_raw)
        except ValueError:
            flash("Choose a scholarship to add to your tracker.", "error")
            return redirect(url_for("student_workflow.tracker"))
        scholarship = Scholarship.query.filter_by(id=scholarship_id, active=True).first()
        if scholarship is None:
            abort(404)
        existing = ScholarshipApplication.query.filter_by(
            user_id=g.current_user.id,
            scholarship_id=scholarship.id,
        ).first()
        if existing:
            flash("This scholarship is already in your application tracker.", "info")
            return redirect(url_for("student_workflow.tracker"))
        values, error = _form_values()
        if error:
            flash(error, "error")
            return redirect(url_for("student_workflow.tracker"))
        try:
            _require_valid_status(values["status"])
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("student_workflow.tracker"))
        application = ScholarshipApplication(
            user_id=g.current_user.id,
            scholarship_id=scholarship.id,
            status=values["status"],
            notes=values["notes"],
            submission_date=values["submission_date"],
            deadline=values["deadline"] or scholarship.deadline,
            application_reference=values["application_reference"],
        )
        db.session.add(application)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("This scholarship is already in your application tracker.", "info")
        else:
            flash("Scholarship added to your private application tracker.", "success")
        return redirect(url_for("student_workflow.tracker"))

    applications = ScholarshipApplication.query.filter_by(user_id=g.current_user.id).join(
        Scholarship, ScholarshipApplication.scholarship_id == Scholarship.id
    ).order_by(ScholarshipApplication.updated_at.desc()).all()
    upcoming, overdue = deadline_summary(applications)
    scholarships = Scholarship.query.filter_by(active=True).order_by(Scholarship.name).all()
    return render_template(
        "tracker.html",
        applications=applications,
        scholarships=scholarships,
        statuses=APPLICATION_STATUSES,
        upcoming=upcoming,
        overdue=overdue,
        active_count=sum(item.status in ACTIVE_APPLICATION_STATUSES for item in applications),
        submitted_count=sum(item.status in {"Submitted", "Under Review", "Approved", "Rejected"} for item in applications),
        today=date.today(),
    )


@student_workflow_bp.post("/workspace/tracker/<int:application_id>")
@login_required
def update_application(application_id):
    if not _check_csrf():
        return redirect(url_for("student_workflow.tracker"))
    application = _owned_application(application_id)
    values, error = _form_values()
    if error:
        flash(error, "error")
        return redirect(url_for("student_workflow.tracker"))
    try:
        _require_valid_status(values["status"])
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("student_workflow.tracker"))
    application.status = values["status"]
    application.notes = values["notes"]
    application.submission_date = values["submission_date"]
    application.deadline = values["deadline"]
    application.application_reference = values["application_reference"]
    db.session.commit()
    flash("Tracker details updated.", "success")
    return redirect(url_for("student_workflow.tracker"))


@student_workflow_bp.post("/workspace/tracker/<int:application_id>/delete")
@login_required
def delete_application(application_id):
    if not _check_csrf():
        return redirect(url_for("student_workflow.tracker"))
    application = _owned_application(application_id)
    db.session.delete(application)
    db.session.commit()
    flash("Application tracker entry removed.", "success")
    return redirect(url_for("student_workflow.tracker"))


AI_DATA_CONSENT_VERSION = "2026-11-26-v1"


@student_workflow_bp.get("/workspace/settings")
@login_required
def settings():
    return render_template(
        "settings.html",
        account=g.current_user,
        ai_consent_version=AI_DATA_CONSENT_VERSION,
    )


@student_workflow_bp.post("/workspace/settings/ai-consent")
@login_required
def update_ai_consent():
    if not _check_csrf():
        return redirect(url_for("student_workflow.settings"))

    action = request.form.get("action", "")

    if action == "accept":
        if request.form.get("confirm_ai_consent") != "yes":
            flash("Please confirm the AI privacy notice before enabling the assistant.", "error")
            return redirect(url_for("student_workflow.settings"))

        g.current_user.ai_data_consent_at = datetime.now(timezone.utc)
        g.current_user.ai_data_consent_version = AI_DATA_CONSENT_VERSION
        flash("AI assistant consent enabled. You can revoke it here at any time.", "success")

    elif action == "revoke":
        g.current_user.ai_data_consent_at = None
        g.current_user.ai_data_consent_version = None
        flash("AI assistant consent revoked. Future AI requests will be blocked.", "success")

    else:
        flash("Invalid privacy preference. Please try again.", "error")
        return redirect(url_for("student_workflow.settings"))

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("We couldn't update your privacy preference. Please try again.", "error")

    return redirect(url_for("student_workflow.settings"))

@student_workflow_bp.post("/workspace/settings/delete-account")
@login_required
def delete_account():
    if not _check_csrf():
        return redirect(url_for("student_workflow.settings"))

    if request.form.get("confirm_delete", "").strip() != "DELETE":
        flash('Type DELETE exactly to confirm account deletion.', "error")
        return redirect(url_for("student_workflow.settings"))

    account = User.query.filter_by(id=g.current_user.id).first_or_404()

    try:
        db.session.delete(account)
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Account deletion failed. Please try again.", "error")
        return redirect(url_for("student_workflow.settings"))

    session.clear()
    flash("Your EduBridge account and associated records have been deleted.", "success")
    return redirect(url_for("auth.login"))
