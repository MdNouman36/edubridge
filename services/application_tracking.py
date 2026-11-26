from datetime import date, timedelta


ACTIVE_APPLICATION_STATUSES = {"Not Started", "Preparing Documents", "Ready to Apply"}


def deadline_summary(applications, today=None):
    """Return active records due in 30 days and already overdue, sorted by date."""
    today = today or date.today()
    upcoming = []
    overdue = []
    for application in applications:
        if application.status not in ACTIVE_APPLICATION_STATUSES or not application.deadline:
            continue
        if application.deadline < today:
            overdue.append(application)
        elif application.deadline <= today + timedelta(days=30):
            upcoming.append(application)
    return (
        sorted(upcoming, key=lambda item: item.deadline),
        sorted(overdue, key=lambda item: item.deadline),
    )
