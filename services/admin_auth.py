"""Server-side allowlist checks for EduBridge administrators."""


def normalize_admin_emails(value):
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, (tuple, list, set, frozenset)):
        values = value
    else:
        values = ()
    return frozenset(
        str(email).strip().casefold()
        for email in values
        if str(email).strip()
    )


def is_admin_user(user, configured_emails=()):
    """Return true only for an authenticated account on the configured allowlist."""
    if user is None:
        return False
    email = str(getattr(user, "email", "") or "").strip().casefold()
    allowed = normalize_admin_emails(configured_emails)
    return bool(email and allowed and email in allowed)
