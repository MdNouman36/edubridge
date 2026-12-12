from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, g, redirect, render_template, url_for

from models import SavedScholarship, Scholarship, ScholarshipApplication
from services.application_tracking import ACTIVE_APPLICATION_STATUSES, deadline_summary
from services.eligibility import evaluate_all, profile_completion

main_bp = Blueprint("main", __name__)


@main_bp.get("/")
def landing():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    return render_template("landing.html")


@main_bp.get("/dashboard")
def dashboard():
    if not g.current_user:
        return redirect(url_for("auth.login", next=url_for("main.dashboard")))
    student_profile = g.current_user.profile
    scholarships = Scholarship.query.filter_by(active=True).order_by(Scholarship.name).all()
    eligibility_results = evaluate_all(student_profile, scholarships)
    eligible_count = sum(result.status == "eligible" for result in eligibility_results)
    potential_count = sum(result.status == "potential" for result in eligibility_results)
    insufficient_count = sum(result.status == "insufficient_information" for result in eligibility_results)
    ineligible_count = sum(result.status == "ineligible" for result in eligibility_results)
    completion, missing_profile_fields = profile_completion(student_profile, g.current_user.name)
    recommendations = [
        result for result in eligibility_results
        if result.status != "ineligible"
    ][:3]
    saved_rows = SavedScholarship.query.filter_by(user_id=g.current_user.id).order_by(
        SavedScholarship.created_at.desc()
    ).all()
    applications = ScholarshipApplication.query.filter_by(user_id=g.current_user.id).join(
        Scholarship, ScholarshipApplication.scholarship_id == Scholarship.id
    ).order_by(ScholarshipApplication.updated_at.desc()).all()
    upcoming_deadlines, overdue_applications = deadline_summary(applications)
    return render_template(
        "dashboard.html",
        scholarship_count=len(scholarships),
        eligible_count=eligible_count,
        potential_count=potential_count,
        insufficient_count=insufficient_count,
        ineligible_count=ineligible_count,
        profile_completion=completion,
        missing_profile_fields=missing_profile_fields,
        recommendations=recommendations,
        saved_count=len(saved_rows),
        recent_saved=[row.scholarship for row in saved_rows[:3]],
        application_count=len(applications),
        active_application_count=sum(item.status in ACTIVE_APPLICATION_STATUSES for item in applications),
        submitted_application_count=sum(item.status in {"Submitted", "Under Review", "Approved", "Rejected"} for item in applications),
        recent_applications=applications[:3],
        upcoming_deadlines=upcoming_deadlines[:3],
        overdue_application_count=len(overdue_applications),
        today_label=datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A, %d %B %Y"),
    )
