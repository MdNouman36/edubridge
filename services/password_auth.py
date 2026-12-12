"""Password, token, and privacy-preserving authentication helpers."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets

from flask import current_app
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as postgresql_insertss
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db
from models import AuthRateLimitBucket, AuthenticationToken


EMAIL_VERIFICATION = "email_verification"
PASSWORD_RESET = "password_reset"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128


class InvalidEmail(ValueError):
    pass


_LOCAL_PART = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
_DOMAIN_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def normalize_email(value):
    if not isinstance(value, str) or len(value) > 512:
        raise InvalidEmail("Enter a valid email address.")
    address = value.strip()
    if any(character.isspace() or ord(character) < 32 for character in address) or address.count("@") != 1:
        raise InvalidEmail("Enter a valid email address.")
    local_part, domain = address.rsplit("@", 1)
    if (
        not local_part
        or len(local_part) > 64
        or local_part.startswith(".")
        or local_part.endswith(".")
        or ".." in local_part
        or not _LOCAL_PART.fullmatch(local_part)
        or not domain
        or len(domain) > 253
    ):
        raise InvalidEmail("Enter a valid email address.")
    try:
        ascii_domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise InvalidEmail("Enter a valid email address.") from error
    labels = ascii_domain.split(".")
    if any(not _DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise InvalidEmail("Enter a valid email address.")
    normalized = f"{local_part.casefold()}@{ascii_domain}"
    if len(normalized) > 320:
        raise InvalidEmail("Enter a valid email address.")
    return normalized


def password_error(password, confirmation=None):
    if not isinstance(password, str):
        return "Enter a password."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Use no more than {MAX_PASSWORD_LENGTH} characters."
    if "\x00" in password or any(ord(character) < 32 and character not in "\t\n\r" for character in password):
        return "The password contains unsupported characters."
    if confirmation is not None and not hmac.compare_digest(password, str(confirmation)):
        return "The passwords do not match."
    return None


def hash_password(password):
    return generate_password_hash(password, method="scrypt")


def password_matches(stored_hash, password):
    try:
        return bool(stored_hash) and check_password_hash(stored_hash, password)
    except (TypeError, ValueError):
        return False


def dummy_password_check(password):
    """Spend roughly the same password-hash cost for unknown accounts."""
    dummy_hash = current_app.extensions.get("auth_dummy_password_hash")
    if dummy_hash is None:
        dummy_hash = hash_password(secrets.token_urlsafe(24))
        current_app.extensions["auth_dummy_password_hash"] = dummy_hash
    password_matches(dummy_hash, password)


def issue_auth_token(user, purpose, expires_at):
    if purpose not in {EMAIL_VERIFICATION, PASSWORD_RESET}:
        raise ValueError("Unsupported authentication token purpose.")
    now = datetime.now(timezone.utc)
    AuthenticationToken.query.filter_by(
        user_id=user.id,
        purpose=purpose,
        used_at=None,
    ).update({"used_at": now}, synchronize_session=False)
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    db.session.add(AuthenticationToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=token_hash,
        created_at=now,
        expires_at=expires_at,
    ))
    return raw_token


def token_hash(raw_token):
    if not isinstance(raw_token, str) or not 20 <= len(raw_token) <= 200:
        return None
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def find_valid_token(raw_token, purpose):
    digest = token_hash(raw_token)
    if not digest:
        return None
    now = datetime.now(timezone.utc)
    return AuthenticationToken.query.filter(
        AuthenticationToken.token_hash == digest,
        AuthenticationToken.purpose == purpose,
        AuthenticationToken.used_at.is_(None),
        AuthenticationToken.expires_at > now,
    ).first()


def consume_rate_limit(action, subjects, *, window_seconds, limit_by_scope):
    """Increment rate-limit buckets using HMACs; raw email and IP are not stored."""
    secret = str(current_app.config.get("SECRET_KEY") or "").encode("utf-8")
    if not secret:
        raise RuntimeError("Authentication rate limits require SECRET_KEY.")
    now = datetime.now(timezone.utc)
    window_epoch = int(now.timestamp()) // window_seconds * window_seconds
    window_start = datetime.fromtimestamp(window_epoch, timezone.utc)
    allowed = True
    try:
        for scope, subject in subjects:
            normalized = str(subject or "unknown").strip().casefold()
            digest = hmac.new(
                secret,
                f"auth-v2:{action}:{scope}:{normalized}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            insert_function = postgresql_insert if db.engine.dialect.name == "postgresql" else sqlite_insert
            statement = insert_function(AuthRateLimitBucket).values(
                action=action,
                key_hash=digest,
                window_start=window_start,
                count=1,
            ).on_conflict_do_update(
                index_elements=[
                    AuthRateLimitBucket.action,
                    AuthRateLimitBucket.key_hash,
                    AuthRateLimitBucket.window_start,
                ],
                set_={"count": AuthRateLimitBucket.count + 1},
            )
            db.session.execute(statement)
            bucket_count = db.session.execute(
                select(AuthRateLimitBucket.count).where(
                    AuthRateLimitBucket.action == action,
                    AuthRateLimitBucket.key_hash == digest,
                    AuthRateLimitBucket.window_start == window_start,
                )
            ).scalar_one()
            if bucket_count > limit_by_scope.get(scope, limit_by_scope.get("default", 1)):
                allowed = False

        # Retain only a short operational window, not an authentication history.
        db.session.execute(delete(AuthRateLimitBucket).where(
            AuthRateLimitBucket.window_start < now - timedelta(days=2)
        ))
        db.session.commit()
        return allowed
    except Exception:
        db.session.rollback()
        raise
