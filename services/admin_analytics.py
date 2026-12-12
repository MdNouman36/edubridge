"""Real, date-bounded platform analytics for the Admin Portal."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func

from extensions import db
from models import (
    Scholarship,
    ScholarshipApplication,
    SavedScholarship,
    StudentProfile,
    User,
)
from services.admin_auth import normalize_admin_emails
from services.eligibility import profile_completion


ANALYTICS_TIMEZONE = ZoneInfo("Asia/Kolkata")


def _students(query):
    emails = normalize_admin_emails(current_app.config.get("ADMIN_EMAILS", ()))
    if emails:
        query = query.filter(func.lower(User.email).notin_(emails))
    return query


def _bounds(start_date, end_date):
    start_local = datetime.combine(start_date, time.min, tzinfo=ANALYTICS_TIMEZONE)
    end_local = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=ANALYTICS_TIMEZONE)
    start = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_exclusive = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    return start, end_exclusive


def _local_day(column):
    return func.date(column, "+05:30")


def collect_analytics(start_date, end_date):
    """Summarize stored timestamps and current values without inventing history."""
    start, end_exclusive = _bounds(start_date, end_date)
    base_students = _students(User.query)
    registration_rows = _students(User.query).filter(
        User.created_at >= start, User.created_at < end_exclusive
    ).with_entities(_local_day(User.created_at), func.count(User.id)).group_by(
        _local_day(User.created_at)
    ).order_by(_local_day(User.created_at)).all()

    save_query = SavedScholarship.query.join(User, SavedScholarship.user_id == User.id)
    application_query = ScholarshipApplication.query.join(
        User, ScholarshipApplication.user_id == User.id
    )
    save_query = _students(save_query).filter(
        SavedScholarship.created_at >= start, SavedScholarship.created_at < end_exclusive
    )
    application_query = _students(application_query).filter(
        ScholarshipApplication.created_at >= start,
        ScholarshipApplication.created_at < end_exclusive,
    )

    saves_by_day = save_query.with_entities(
        _local_day(SavedScholarship.created_at), func.count(SavedScholarship.id)
    ).group_by(_local_day(SavedScholarship.created_at)).all()
    applications_by_day = application_query.with_entities(
        _local_day(ScholarshipApplication.created_at), func.count(ScholarshipApplication.id)
    ).group_by(_local_day(ScholarshipApplication.created_at)).all()
    saves_by_day = {str(day): count for day, count in saves_by_day}
    applications_by_day = {str(day): count for day, count in applications_by_day}
    registrations_by_day = {str(day): count for day, count in registration_rows}

    timeline = []
    cursor = start_date
    while cursor <= end_date:
        key = cursor.isoformat()
        timeline.append({
            "date": key,
            "registrations": registrations_by_day.get(key, 0),
            "saves": saves_by_day.get(key, 0),
            "applications": applications_by_day.get(key, 0),
        })
        cursor += timedelta(days=1)

    status_rows = application_query.with_entities(
        ScholarshipApplication.status, func.count(ScholarshipApplication.id)
    ).group_by(ScholarshipApplication.status).all()
    status_counts = {status: count for status, count in status_rows}
    top_saved = save_query.join(
        Scholarship, SavedScholarship.scholarship_id == Scholarship.id
    ).with_entities(
        Scholarship.id, Scholarship.name, Scholarship.provider,
        func.count(SavedScholarship.id).label("save_count"),
    ).group_by(Scholarship.id).order_by(func.count(SavedScholarship.id).desc(), Scholarship.name).limit(8).all()

    current_saves = _students(
        SavedScholarship.query.join(User, SavedScholarship.user_id == User.id)
    ).count()
    current_applications = _students(
        ScholarshipApplication.query.join(User, ScholarshipApplication.user_id == User.id)
    ).count()
    suspended_count = base_students.filter(User.is_suspended.is_(True)).count()
    complete_profiles = 0
    incomplete_profiles = 0
    profile_rows = _students(User.query.outerjoin(
        StudentProfile, StudentProfile.user_id == User.id
    )).with_entities(User.name, StudentProfile).all()
    completion_total = 0
    for name, profile in profile_rows:
        completion, _missing = profile_completion(profile, name)
        completion_total += completion
        if completion == 100:
            complete_profiles += 1
        else:
            incomplete_profiles += 1

    return {
        "registered_students": base_students.count(),
        "suspended_students": suspended_count,
        "registrations_in_period": sum(registrations_by_day.values()),
        "scholarship_count": Scholarship.query.count(),
        "active_scholarship_count": Scholarship.query.filter_by(active=True).count(),
        "saves_in_period": sum(saves_by_day.values()),
        "applications_in_period": sum(applications_by_day.values()),
        "current_saves": current_saves,
        "current_applications": current_applications,
        "application_status_counts": status_counts,
        "top_saved_scholarships": [
            {"id": row.id, "name": row.name, "provider": row.provider, "count": row.save_count}
            for row in top_saved
        ],
        "profile_completion_average": round(completion_total / len(profile_rows)) if profile_rows else 0,
        "complete_profiles": complete_profiles,
        "incomplete_profiles": incomplete_profiles,
        "timeline": timeline,
        "start_date": start_date,
        "end_date": end_date,
        "generated_at": datetime.now(timezone.utc),
    }
