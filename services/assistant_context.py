"""Build small, account-scoped context packets for the scholarship assistant."""

import re

from models import AssistantMessage, SavedScholarship, Scholarship, ScholarshipApplication
from services.eligibility import evaluate_all, profile_completion


def _normalized(value):
    return " ".join(re.sub(r"[^\w]+", " ", str(value or "").casefold()).split())


def _requested_topic(message, history):
    text = " ".join([*(item.get("content", "") for item in history[-6:]), message]).casefold()
    career_terms = (
        "career", "job", "internship", "profession", "occupation", "industry", "role",
        "placement", "resume", "résumé", "cv", "interview", "portfolio",
    )
    education_terms = (
        "skill", "roadmap", "programming language", "technology", "tech stack", "project idea",
        "certification", "course", "higher education", "masters", "master's", "phd", "postgraduate",
        "degree path", "degree options", "university", "college major", "what should i study",
        "what should i learn", "learning path", "study path",
    )
    scholarship_terms = ("scholarship", "scheme", "grant", "financial aid", "student aid", "education support")
    career = any(term in text for term in career_terms)
    education = any(term in text for term in education_terms)
    scholarship_domain = any(term in text for term in scholarship_terms)
    generic_next = ("next step", "what should i do next", "what next", "how can i apply")
    scholarship_next = ("deadline", "tracker", "application status", "submitted", "how can i apply")
    generic_documents = ("document", "certificate", "paperwork")
    return {
        "match": scholarship_domain or any(term in text for term in ("eligible", "eligibility", "qualify")),
        "next": (not career and any(term in text for term in generic_next))
        or (scholarship_domain and any(term in text for term in scholarship_next)),
        "documents": any(term in text for term in generic_documents)
        and (scholarship_domain or not career),
        "career": career,
        "education": education,
        "history_text": text,
    }


def _profile_for_matching(profile):
    if profile is None:
        return None
    fields = (
        "age", "gender", "state", "education_level", "course", "academic_year",
        "marks_or_cgpa", "annual_family_income", "category", "disability_status",
    )
    return {field: getattr(profile, field, None) for field in fields if getattr(profile, field, None) not in (None, "")}


def _education_profile(profile):
    """Return only stored education details useful for career guidance."""
    fields = ("education_level", "course", "academic_year", "institution")
    available = {
        field: getattr(profile, field, None)
        for field in fields
        if getattr(profile, field, None) not in (None, "")
    } if profile is not None else {}
    return {
        "known_education_details": available,
        "missing_education_details": [field for field in fields[:3] if field not in available],
        "not_collected_by_profile": ["skills", "interests", "career_goals"],
    }


def _scholarship_packet(scholarship, result):
    deadline = scholarship.deadline.isoformat() if scholarship.deadline else None
    return {
        "id": scholarship.id,
        "name": scholarship.name,
        "provider": scholarship.provider,
        "description": scholarship.description,
        "benefit": scholarship.benefits,
        "deadline": deadline,
        "eligibility_criteria": scholarship.eligibility_criteria or {},
        "required_documents": scholarship.required_documents or [],
        "profile_comparison": {
            "status": result.status,
            "reasons": result.reasons,
            "missing": result.missing,
            "advisories": result.advisories,
            "match_score_percent": result.score_percent,
            "matched_criteria": result.matched_criteria,
            "matched_criteria_count": result.matched_criteria_count,
            "scored_criteria_count": result.scored_criteria_count,
            "total_criteria_count": result.total_criteria_count,
            "unscored_criteria_count": result.unscored_criteria_count,
            "criterion_checks": [
                {"label": check.label, "outcome": check.outcome, "explanation": check.explanation}
                for check in result.criterion_checks
            ],
        } if result else None,
        "information_verified": bool(scholarship.information_verified),
        "source_checked_at": scholarship.source_checked_at.isoformat() if scholarship.source_checked_at else None,
    }


def _trusted_sources(scholarships, results_by_id):
    """Return catalog-backed links separately, so model text cannot create links."""
    return [
        {
            "scholarship_id": scholarship.id,
            "name": scholarship.name,
            "provider": scholarship.provider,
            "official_url": scholarship.official_url,
            "information_url": scholarship.information_url,
            "deadline": scholarship.deadline.isoformat() if scholarship.deadline else None,
            "benefit": scholarship.benefits,
            "information_verified": bool(scholarship.information_verified),
            "source_checked_at": scholarship.source_checked_at.isoformat() if scholarship.source_checked_at else None,
            "guideline_version": (scholarship.eligibility_criteria or {}).get("guideline_version"),
            "eligibility_status": results_by_id[scholarship.id].status if scholarship.id in results_by_id else None,
            "eligibility_status_label": results_by_id[scholarship.id].status_label if scholarship.id in results_by_id else None,
            "match_score_percent": results_by_id[scholarship.id].score_percent if scholarship.id in results_by_id else None,
            "matched_criteria_count": results_by_id[scholarship.id].matched_criteria_count if scholarship.id in results_by_id else 0,
            "scored_criteria_count": results_by_id[scholarship.id].scored_criteria_count if scholarship.id in results_by_id else 0,
            "unscored_criteria_count": results_by_id[scholarship.id].unscored_criteria_count if scholarship.id in results_by_id else 0,
        }
        for scholarship in scholarships
    ]


def build_assistant_context(user, message, history):
    """Select only relevant profile, catalog, saved and tracker details for one turn."""
    scholarships = Scholarship.query.filter_by(active=True).order_by(Scholarship.name).all()
    topic = _requested_topic(message, history)
    all_results = evaluate_all(user.profile, scholarships)
    results_by_id = {result.scholarship.id: result for result in all_results}

    # Resolve named scholarships from this turn and recent conversation. This is
    # retrieval only; all generated answers still come from the configured LLM.
    named = []
    for scholarship in scholarships:
        normalized_name = _normalized(scholarship.name)
        if normalized_name and normalized_name in _normalized(topic["history_text"]):
            named.append(scholarship)
    if named:
        selected = named[:4]
    elif topic["match"]:
        preferred = [item for item in all_results if item.status != "ineligible"] or all_results
        selected = [item.scholarship for item in preferred[:6]]
    else:
        domain_terms = ("scholarship", "scheme", "grant", "financial aid", "student aid", "education support")
        scholarship_related = topic["match"] or topic["next"] or topic["documents"] or any(
            term in topic["history_text"] for term in domain_terms
        )
        if not scholarship_related:
            selected = []
        else:
            include_personal = topic["next"] or topic["documents"]
            saved_ids = []
            tracked_ids = []
            if include_personal:
                saved_ids = [row.scholarship_id for row in SavedScholarship.query.filter_by(user_id=user.id).order_by(SavedScholarship.created_at.desc()).limit(4)]
                tracked_ids = [row.scholarship_id for row in ScholarshipApplication.query.filter_by(user_id=user.id).order_by(ScholarshipApplication.updated_at.desc()).limit(4)]
            selected_ids = list(dict.fromkeys([*saved_ids, *tracked_ids]))
            selected = [item for item in scholarships if item.id in selected_ids][:4]
            if not selected:
                preferred = [item for item in all_results if item.status != "ineligible"] or all_results
                selected = [item.scholarship for item in preferred[:3]]

    selected_ids = {item.id for item in selected}
    context = {
        "profile_match_details": _profile_for_matching(user.profile) if topic["match"] else None,
        "career_guidance_requested": bool(topic["career"] or topic["education"]),
        "student_education_profile": _education_profile(user.profile) if topic["career"] or topic["education"] else None,
        "scholarships": [_scholarship_packet(item, results_by_id.get(item.id)) for item in selected],
        "sources": _trusted_sources(selected, results_by_id),
        "saved_scholarships": [],
        "application_tracker": [],
        "profile_completion": None,
    }

    if topic["next"] or topic["documents"]:
        saved_rows = SavedScholarship.query.filter(
            SavedScholarship.user_id == user.id,
            SavedScholarship.scholarship_id.in_(selected_ids),
        ).order_by(SavedScholarship.created_at.desc()).all() if selected_ids else []
        context["saved_scholarships"] = [
            {"scholarship": row.scholarship.name, "deadline": row.scholarship.deadline.isoformat() if row.scholarship.deadline else None}
            for row in saved_rows
        ]
        tracker_rows = ScholarshipApplication.query.filter(
            ScholarshipApplication.user_id == user.id,
            ScholarshipApplication.scholarship_id.in_(selected_ids),
        ).order_by(ScholarshipApplication.updated_at.desc()).all() if selected_ids else []
        context["application_tracker"] = [
            {
                "scholarship": row.scholarship.name,
                "status": row.status,
                "deadline": row.deadline.isoformat() if row.deadline else None,
                "submission_date": row.submission_date.isoformat() if row.submission_date else None,
            }
            for row in tracker_rows
        ]
        if topic["next"]:
            completion, missing = profile_completion(user.profile, user.name)
            context["profile_completion"] = {"percent": completion, "missing_fields": missing}

    return context


def conversation_history(conversation, limit=10):
    """Return a bounded recent history without source metadata or other users' data."""
    if conversation is None:
        return []
    rows = (
        AssistantMessage.query.filter_by(conversation_id=conversation.id)
        .order_by(AssistantMessage.created_at.desc(), AssistantMessage.id.desc())
        .limit(limit).all()
    )
    return [{"role": row.role, "content": row.content[:3000]} for row in reversed(rows)]
