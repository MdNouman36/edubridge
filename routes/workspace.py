from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from extensions import db
from models import SavedScholarship, Scholarship, StudentProfile
from routes.auth import login_required
from services.eligibility import application_today, evaluate_all, profile_completion
from services.scholarship_service import list_scholarships

workspace_bp = Blueprint("workspace", __name__)

STATES = [
    "Andaman and Nicobar Islands", "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar",
    "Chandigarh", "Chhattisgarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jammu and Kashmir", "Jharkhand",
    "Karnataka", "Kerala", "Ladakh", "Lakshadweep", "Madhya Pradesh", "Maharashtra",
    "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Puducherry", "Punjab",
    "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh",
    "Uttarakhand", "West Bengal",
]
GENDERS = ["Female", "Male", "Non-binary", "Prefer not to say"]
EDUCATION_LEVELS = ["Class 9", "Class 10", "Class 11", "Class 12", "Diploma", "Undergraduate", "Postgraduate", "PhD"]
ACADEMIC_YEARS = ["Class 9", "Class 10", "Class 11", "Class 12", "1st year", "2nd year", "2nd year (lateral entry)", "3rd year", "4th year", "5th year", "Final year"]
CATEGORIES = ["General", "EWS", "OBC", "SC", "ST", "EBC", "DNT", "Minority", "Other", "Prefer not to say"]
DISABILITY_OPTIONS = ["40% or more", "Below 40%", "Not applicable", "Not sure", "Prefer not to say"]

FEATURE_REDIRECTS = {
    "my-profile": "workspace.profile",
    "scholarships": "workspace.explorer",
    "explorer": "workspace.explorer",
    "eligibility": "workspace.eligibility",
    "saved-scholarships": "student_workflow.saved",
    "application-tracker": "student_workflow.tracker",
    "tracker": "student_workflow.tracker",
    "ai-assistant": "assistant.chat_page",
    "assistant": "assistant.chat_page",
    "settings": "student_workflow.settings",
}


def _csrf_valid():
    from routes.auth import csrf_valid
    return csrf_valid()


def _profile_values(profile, name):
    if profile is None:
        profile = StudentProfile()
    return {
        "full_name": name or "",
        "age": profile.age,
        "gender": profile.gender or "",
        "state": profile.state or "",
        "district": profile.district or "",
        "education_level": profile.education_level or "",
        "course": profile.course or "",
        "academic_year": profile.academic_year or "",
        "institution": profile.institution or "",
        "marks_or_cgpa": profile.marks_or_cgpa or "",
        "annual_family_income": profile.annual_family_income,
        "category": profile.category or "",
        "disability_status": profile.disability_status or "",
    }


@workspace_bp.route("/workspace/profile", methods=["GET", "POST"])
@login_required
def profile():
    saved_profile = g.current_user.profile
    form_data = _profile_values(saved_profile, g.current_user.name)
    errors = {}

    if request.method == "POST":
        if not _csrf_valid():
            flash("Your form session expired. Reload the page and try again.", "error")
            return redirect(url_for("workspace.profile"))
        form_data = {key: request.form.get(key, "").strip() for key in form_data}

        full_name = form_data["full_name"]
        if not full_name:
            errors["full_name"] = "Enter your full name."
        elif len(full_name) > 160:
            errors["full_name"] = "Use 160 characters or fewer."

        age = None
        if form_data["age"]:
            try:
                age = int(form_data["age"])
                if not 10 <= age <= 100:
                    errors["age"] = "Enter an age between 10 and 100."
            except ValueError:
                errors["age"] = "Enter a whole number."

        income = None
        if form_data["annual_family_income"]:
            try:
                income = int(form_data["annual_family_income"].replace(",", ""))
                if not 0 <= income <= 100_000_000:
                    errors["annual_family_income"] = "Enter an annual amount from ₹0 to ₹10 crore."
            except ValueError:
                errors["annual_family_income"] = "Enter the annual amount in rupees using digits only."

        choice_fields = {
            "gender": GENDERS,
            "state": STATES,
            "education_level": EDUCATION_LEVELS,
            "academic_year": ACADEMIC_YEARS,
            "category": CATEGORIES,
            "disability_status": DISABILITY_OPTIONS,
        }
        for field, choices in choice_fields.items():
            value = form_data[field]
            if value and value not in choices:
                errors[field] = "Choose one of the listed options."

        max_lengths = {"district": 100, "course": 160, "institution": 200, "marks_or_cgpa": 40}
        for field, maximum in max_lengths.items():
            if len(form_data[field]) > maximum:
                errors[field] = f"Use {maximum} characters or fewer."

        if not errors:
            profile_row = saved_profile or StudentProfile(user_id=g.current_user.id)
            g.current_user.name = full_name
            profile_row.age = age
            profile_row.gender = form_data["gender"] or None
            profile_row.state = form_data["state"] or None
            profile_row.district = form_data["district"] or None
            profile_row.education_level = form_data["education_level"] or None
            profile_row.course = form_data["course"] or None
            profile_row.academic_year = form_data["academic_year"] or None
            profile_row.institution = form_data["institution"] or None
            profile_row.marks_or_cgpa = form_data["marks_or_cgpa"] or None
            profile_row.annual_family_income = income
            profile_row.category = form_data["category"] or None
            profile_row.disability_status = form_data["disability_status"] or None
            if saved_profile is None:
                db.session.add(profile_row)
            try:
                db.session.commit()
                flash("Your student profile has been saved.", "success")
                return redirect(url_for("workspace.profile"))
            except IntegrityError:
                db.session.rollback()
                errors["form"] = "We couldn't save those changes. Please reload and try again."

    completion, missing = profile_completion(saved_profile, g.current_user.name)
    return render_template(
        "profile.html",
        form_data=form_data,
        errors=errors,
        completion=completion,
        missing_fields=missing,
        states=STATES,
        genders=GENDERS,
        education_levels=EDUCATION_LEVELS,
        academic_years=ACADEMIC_YEARS,
        categories=CATEGORIES,
        disability_options=DISABILITY_OPTIONS,
    )


@workspace_bp.get("/workspace/explorer")
@login_required
def explorer():
    today = application_today()
    filters = {
        "q": request.args.get("q", "").strip()[:100],
        "education_level": request.args.get("education_level", "").strip(),
        "state": request.args.get("state", "").strip(),
        "category": request.args.get("category", "").strip(),
        "scholarship_type": request.args.get("scholarship_type", "").strip(),
        "deadline_window": request.args.get("deadline_window", "").strip(),
        "income_fit": request.args.get("income_fit") == "1",
    }
    scholarship_types = sorted({
        item[0] for item in db.session.query(Scholarship.scholarship_type).filter(
            Scholarship.active.is_(True), Scholarship.scholarship_type.isnot(None)
        ).all()
    })
    if filters["education_level"] not in EDUCATION_LEVELS:
        filters["education_level"] = ""
    if filters["state"] not in STATES:
        filters["state"] = ""
    if filters["category"] not in CATEGORIES:
        filters["category"] = ""
    if filters["scholarship_type"] not in scholarship_types:
        filters["scholarship_type"] = ""
    if filters["deadline_window"] not in {"", "open", "30", "60", "90"}:
        filters["deadline_window"] = ""
    student_profile = g.current_user.profile
    income_filter_available = bool(student_profile and student_profile.annual_family_income is not None)
    if filters["income_fit"] and not income_filter_available:
        filters["income_fit"] = False
    scholarships = list_scholarships(
        query=filters["q"],
        education_level=filters["education_level"],
        state=filters["state"],
        category=filters["category"],
        scholarship_type=filters["scholarship_type"],
        family_income=student_profile.annual_family_income if student_profile else None,
        income_fit=filters["income_fit"],
        deadline_window=filters["deadline_window"],
        today=today,
    )
    match_results = evaluate_all(student_profile, scholarships, today=today)
    scholarships = [result.scholarship for result in match_results]
    matches_by_id = {result.scholarship.id: result for result in match_results}
    return render_template(
        "scholarships.html",
        scholarships=scholarships,
        matches_by_id=matches_by_id,
        filters=filters,
        states=STATES,
        education_levels=EDUCATION_LEVELS,
        categories=CATEGORIES,
        scholarship_types=scholarship_types,
        income_filter_available=income_filter_available,
        saved_scholarship_ids={
            row.scholarship_id for row in SavedScholarship.query.filter_by(user_id=g.current_user.id).all()
        },
        today=today,
    )


@workspace_bp.get("/workspace/eligibility")
@login_required
def eligibility():
    today = application_today()
    student_profile = g.current_user.profile
    all_scholarships = Scholarship.query.filter_by(active=True).order_by(Scholarship.name).all()
    results = evaluate_all(student_profile, all_scholarships, today=today)
    groups = {
        "eligible": [result for result in results if result.status == "eligible"],
        "potential": [result for result in results if result.status == "potential"],
        "insufficient_information": [result for result in results if result.status == "insufficient_information"],
        "ineligible": [result for result in results if result.status == "ineligible"],
    }
    completion, missing = profile_completion(student_profile, g.current_user.name)
    return render_template(
        "eligibility.html",
        groups=groups,
        total=len(results),
        profile_missing=missing,
        completion=completion,
        today=today,
    )


@workspace_bp.get("/workspace/<feature>")
@login_required
def preview(feature):
    endpoint = FEATURE_REDIRECTS.get(feature)
    if endpoint is None:
        abort(404)
    return redirect(url_for(endpoint))
