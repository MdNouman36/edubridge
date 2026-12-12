"""Google OAuth and email/password authentication routes."""

from datetime import datetime, timedelta, timezone
from functools import wraps
import hmac
from urllib.parse import urlsplit

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from app import oauth
from extensions import db
from models import AuthenticationToken, User
from services.auth_email import (
    AuthEmailDeliveryError,
    AuthEmailUnavailable,
    auth_email_ready,
    send_auth_email,
)
from services.password_auth import (
    EMAIL_VERIFICATION,
    PASSWORD_RESET,
    InvalidEmail,
    consume_rate_limit,
    dummy_password_check,
    find_valid_token,
    hash_password,
    issue_auth_token,
    normalize_email,
    password_error,
    password_matches,
)


auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _safe_admin_return_target(value):
    """Accept local Admin Portal paths only; never accept an external redirect."""
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not (parsed.path == "/admin" or parsed.path.startswith("/admin/")):
        return None
    return value


def csrf_valid():
    token = session.get("csrf_token")
    submitted = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
    return bool(token and submitted and hmac.compare_digest(token, submitted))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.current_user:
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def _google_configured():
    return bool(current_app.config.get("GOOGLE_CLIENT_ID") and current_app.config.get("GOOGLE_CLIENT_SECRET"))


def _login_context(next_url=None):
    return {
        "next_url": _safe_admin_return_target(next_url),
        "google_configured": _google_configured(),
    }


def _auth_message(title, message, *, status=200):
    return render_template("auth_message.html", message_title=title, message_body=message), status


def _csrf_error():
    return render_template(
        "auth_message.html",
        message_title="Request could not be verified",
        message_body="Reload this page and try again.",
    ), 400


def _request_ip():
    # Do not trust X-Forwarded-For unless a trusted proxy is explicitly configured.
    return request.remote_addr or "unknown"


def _rate_allowed(action, email, *, window, account_limit, ip_limit, account_scope="account"):
    subjects = [("ip", _request_ip())]
    limits = {"ip": ip_limit}
    if email:
        subjects.append((account_scope, email))
        limits[account_scope] = account_limit
    return consume_rate_limit(action, subjects, window_seconds=window, limit_by_scope=limits)


def _rate_limited_response(template, **context):
    flash("Too many attempts. Wait a little while, then try again.", "error")
    return render_template(template, **context), 429


def _verification_url(raw_token):
    # The token is in the URL fragment: browsers do not send fragments to the server.
    return current_app.config["AUTH_PUBLIC_BASE_URL"].rstrip("/") + url_for("auth.verify_email") + "#" + raw_token


def _reset_url(raw_token):
    return current_app.config["AUTH_PUBLIC_BASE_URL"].rstrip("/") + url_for("auth.reset_password") + "#" + raw_token


def _mail_not_configured_response():
    if current_app.config.get("APP_ENV") == "production":
        details = "Configure an HTTPS AUTH_PUBLIC_BASE_URL and authenticated SMTP settings, then retry."
    else:
        details = "Set AUTH_EMAIL_BACKEND=smtp, AUTH_PUBLIC_BASE_URL, SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_USE_TLS=true, SMTP_USE_SSL=false, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM_ADDRESS, then retry."
    return _auth_message(
        "Email delivery is unavailable",
        f"No authentication email was sent. {details}",
        status=503,
    )


def _registration_received_response():
    # Return byte-for-byte identical public copy for new and existing addresses.
    return _auth_message(
        "Registration request received",
        "If this was a new address, EduBridge attempted to send a verification link. This response does not confirm delivery. Existing accounts can use their current sign-in method.",
        status=202,
    )


@auth_bp.get("/login")
def login():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    return render_template("login.html", **_login_context(request.args.get("next")))


@auth_bp.post("/login")
def password_login():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    if not csrf_valid():
        return _csrf_error()

    raw_email = request.form.get("email", "")
    raw_password = request.form.get("password", "")
    try:
        email = normalize_email(raw_email)
    except InvalidEmail:
        email = "invalid-address"

    allowed = _rate_allowed(
        "login",
        email,
        window=current_app.config["AUTH_LOGIN_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_LOGIN_ACCOUNT_LIMIT"],
        ip_limit=current_app.config["AUTH_LOGIN_IP_LIMIT"],
    )
    if not allowed:
        return _rate_limited_response("login.html", **_login_context(request.form.get("next")))

    user = User.query.filter_by(email=email).first() if email != "invalid-address" else None
    password_valid = password_matches(user.password_hash, raw_password) if user and user.password_hash else False
    if not user or not user.password_hash:
        dummy_password_check(raw_password)

    if (
        not user
        or not password_valid
        or not user.email_verified_at
        or user.is_suspended
    ):
        flash("Email or password is incorrect, or email verification is still required.", "error")
        return render_template("login.html", **_login_context(request.form.get("next"))), 401

    user.last_login_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.error("Password sign-in could not be completed (database error).")
        flash("We couldn't sign you in right now. Please try again.", "error")
        return render_template("login.html", **_login_context(request.form.get("next"))), 503

    next_url = _safe_admin_return_target(request.form.get("next"))
    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    session["auth_version"] = user.auth_version
    flash(f"Welcome back to EduBridge, {user.name.split()[0]}.", "success")
    return redirect(next_url or url_for("main.dashboard"))


@auth_bp.get("/register")
def register():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    return render_template("register.html")


@auth_bp.post("/register")
def create_password_account():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    if not csrf_valid():
        return _csrf_error()

    raw_email = request.form.get("email", "")
    try:
        email = normalize_email(raw_email)
        email_problem = None
    except InvalidEmail as error:
        email = None
        email_problem = str(error)

    rate_allowed = _rate_allowed(
        "register",
        email,
        window=current_app.config["AUTH_REGISTER_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_REGISTER_EMAIL_LIMIT"],
        ip_limit=current_app.config["AUTH_REGISTER_IP_LIMIT"],
        account_scope="email",
    )
    if not rate_allowed:
        return _rate_limited_response("register.html", form_email=raw_email)
    if email_problem:
        return render_template("register.html", error=email_problem, form_email=raw_email), 400
    if not auth_email_ready():
        return _mail_not_configured_response()

    name = request.form.get("name", "").strip()
    password = request.form.get("password", "")
    confirmation = request.form.get("confirm_password", "")
    problem = password_error(password, confirmation)
    if not name or len(name) > 160:
        return render_template(
            "register.html",
            error="Enter your name using no more than 160 characters.",
            form_email=raw_email,
            form_name=name,
        ), 400
    if problem:
        return render_template(
            "register.html",
            error=problem,
            form_email=raw_email,
            form_name=name,
        ), 400

    existing = User.query.filter_by(email=email).first()
    allowlisted_admin = email in current_app.config.get("ADMIN_EMAILS", ())
    if existing or allowlisted_admin:
        # A matching address never links providers or creates a second account.
        dummy_password_check(password)
        return _registration_received_response()

    user = User(
        google_sub=None,
        email=email,
        name=name,
        password_hash=hash_password(password),
        email_verified_at=None,
        auth_version=1,
    )
    db.session.add(user)
    try:
        db.session.flush()
        raw_token = issue_auth_token(
            user,
            EMAIL_VERIFICATION,
            datetime.now(timezone.utc) + timedelta(
                minutes=current_app.config["AUTH_VERIFICATION_TOKEN_MINUTES"]
            ),
        )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _registration_received_response()
    except Exception:
        db.session.rollback()
        current_app.logger.error("Password registration could not be completed (database error).")
        return _auth_message("Registration unavailable", "Please try again later.", status=503)

    try:
        send_auth_email(
            user.email,
            "Verify your EduBridge email",
            "Use this one-time link to verify your EduBridge account:\n\n"
            f"{_verification_url(raw_token)}\n\n"
            "This link expires in 24 hours. If you did not request it, you can ignore this message.",
        )
    except (AuthEmailUnavailable, AuthEmailDeliveryError):
        current_app.logger.error("Registration verification delivery was unavailable.")
    return _registration_received_response()


@auth_bp.get("/verify-email")
def verify_email():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    return render_template("verify_email.html")


@auth_bp.post("/verify-email")
def consume_email_verification():
    if not csrf_valid():
        return _csrf_error()
    if not _rate_allowed(
        "verify",
        None,
        window=current_app.config["AUTH_VERIFY_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_VERIFY_ACCOUNT_LIMIT"],
        ip_limit=current_app.config["AUTH_VERIFY_IP_LIMIT"],
    ):
        return _rate_limited_response("verify_email.html")
    token = find_valid_token(request.form.get("token", ""), EMAIL_VERIFICATION)
    if token is None:
        return _auth_message("Verification link unavailable", "This link is invalid, expired, or already used.", status=400)
    now = datetime.now(timezone.utc)
    user = db.session.get(User, token.user_id)
    if user is None or user.is_suspended:
        return _auth_message("Verification link unavailable", "This link is invalid, expired, or already used.", status=400)
    changed = AuthenticationToken.query.filter_by(
        id=token.id,
        used_at=None,
    ).filter(AuthenticationToken.expires_at > now).update(
        {"used_at": now}, synchronize_session=False
    )
    if changed != 1:
        db.session.rollback()
        return _auth_message("Verification link unavailable", "This link is invalid, expired, or already used.", status=400)
    user.email_verified_at = now
    user.auth_version += 1
    AuthenticationToken.query.filter(
        AuthenticationToken.user_id == user.id,
        AuthenticationToken.purpose == EMAIL_VERIFICATION,
        AuthenticationToken.used_at.is_(None),
    ).update({"used_at": now}, synchronize_session=False)
    db.session.commit()
    return _auth_message("Email verified", "Your email is verified. You can now sign in with your password.")


@auth_bp.get("/verify/resend")
def resend_verification_page():
    return render_template("resend_verification.html")


@auth_bp.post("/verify/resend")
def resend_verification():
    if not csrf_valid():
        return _csrf_error()
    raw_email = request.form.get("email", "")
    try:
        email = normalize_email(raw_email)
    except InvalidEmail:
        email = "invalid-address"
    if not _rate_allowed(
        "verify_resend",
        email,
        window=current_app.config["AUTH_VERIFY_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_VERIFY_ACCOUNT_LIMIT"],
        ip_limit=current_app.config["AUTH_VERIFY_IP_LIMIT"],
    ):
        return _rate_limited_response("resend_verification.html")
    if not auth_email_ready():
        return _mail_not_configured_response()
    password = request.form.get("password", "")
    user = User.query.filter_by(email=email).first() if email != "invalid-address" else None
    has_password = bool(user and user.password_hash)
    valid = bool(
        user
        and (password_matches(user.password_hash, password) if has_password else True)
    )
    if not valid:
        dummy_password_check(password)
    if valid and user and not user.email_verified_at and not user.is_suspended:
        raw_token = issue_auth_token(
            user,
            EMAIL_VERIFICATION,
            datetime.now(timezone.utc) + timedelta(
                minutes=current_app.config["AUTH_VERIFICATION_TOKEN_MINUTES"]
            ),
        )
        db.session.commit()
        try:
            send_auth_email(
                user.email,
                "Verify your EduBridge email",
                "Use this one-time link to verify your EduBridge account:\n\n"
                f"{_verification_url(raw_token)}\n\nThis link expires in 24 hours.",
            )
        except (AuthEmailUnavailable, AuthEmailDeliveryError):
            current_app.logger.error("Verification resend delivery was unavailable.")
    return _auth_message(
        "Verification request received",
        "If the account needs verification, EduBridge attempted to send a new link. This response does not confirm account existence or delivery.",
        status=202,
    )


@auth_bp.get("/forgot-password")
def forgot_password():
    return render_template("forgot_password.html")


@auth_bp.post("/forgot-password")
def send_password_reset():
    if not csrf_valid():
        return _csrf_error()
    raw_email = request.form.get("email", "")
    try:
        email = normalize_email(raw_email)
    except InvalidEmail:
        email = "invalid-address"
    if not _rate_allowed(
        "password_reset_request",
        email,
        window=current_app.config["AUTH_RESET_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_RESET_ACCOUNT_LIMIT"],
        ip_limit=current_app.config["AUTH_RESET_IP_LIMIT"],
    ):
        return _rate_limited_response("forgot_password.html")
    if not auth_email_ready():
        return _mail_not_configured_response()

    user = User.query.filter_by(email=email).first() if email != "invalid-address" else None
    if user and user.email_verified_at and not user.is_suspended:
        raw_token = issue_auth_token(
            user,
            PASSWORD_RESET,
            datetime.now(timezone.utc) + timedelta(
                minutes=current_app.config["AUTH_RESET_TOKEN_MINUTES"]
            ),
        )
        db.session.commit()
        try:
            send_auth_email(
                user.email,
                "Reset your EduBridge password",
                "Use this one-time link to reset your EduBridge password:\n\n"
                f"{_reset_url(raw_token)}\n\nThis link expires in 30 minutes. If you did not request it, you can ignore this message.",
            )
        except (AuthEmailUnavailable, AuthEmailDeliveryError):
            current_app.logger.error("Password reset delivery was unavailable.")
    return _auth_message(
        "Password recovery request received",
        "If this address belongs to a verified EduBridge account, EduBridge attempted to send a password setup or reset link. This response does not confirm account existence or delivery.",
        status=202,
    )


@auth_bp.get("/reset-password")
def reset_password():
    return render_template("reset_password.html")


@auth_bp.post("/reset-password")
def consume_password_reset():
    if not csrf_valid():
        return _csrf_error()
    if not _rate_allowed(
        "password_reset_complete",
        None,
        window=current_app.config["AUTH_RESET_WINDOW_SECONDS"],
        account_limit=current_app.config["AUTH_RESET_ACCOUNT_LIMIT"],
        ip_limit=current_app.config["AUTH_RESET_IP_LIMIT"],
    ):
        return _rate_limited_response("reset_password.html")
    password = request.form.get("password", "")
    confirmation = request.form.get("confirm_password", "")
    problem = password_error(password, confirmation)
    if problem:
        return render_template("reset_password.html", error=problem), 400

    token = find_valid_token(request.form.get("token", ""), PASSWORD_RESET)
    if token is None:
        return _auth_message("Reset link unavailable", "This link is invalid, expired, or already used.", status=400)
    now = datetime.now(timezone.utc)
    user = db.session.get(User, token.user_id)
    if user is None or not user.email_verified_at or user.is_suspended:
        return _auth_message("Reset link unavailable", "This link is invalid, expired, or already used.", status=400)
    changed = AuthenticationToken.query.filter_by(
        id=token.id,
        used_at=None,
    ).filter(AuthenticationToken.expires_at > now).update(
        {"used_at": now}, synchronize_session=False
    )
    if changed != 1:
        db.session.rollback()
        return _auth_message("Reset link unavailable", "This link is invalid, expired, or already used.", status=400)
    user.password_hash = hash_password(password)
    user.auth_version += 1
    AuthenticationToken.query.filter(
        AuthenticationToken.user_id == user.id,
        AuthenticationToken.purpose == PASSWORD_RESET,
        AuthenticationToken.used_at.is_(None),
    ).update({"used_at": now}, synchronize_session=False)
    db.session.commit()
    session.clear()
    return _auth_message("Password updated", "Your password was changed. Sign in again with the new password.")


@auth_bp.get("/google")
def google_login():
    if not _google_configured():
        flash("Google sign-in is not configured yet. Follow the setup steps in README.md, then restart EduBridge.", "warning")
        return redirect(url_for("auth.login"))
    callback_url = url_for("auth.google_callback", _external=True)
    next_url = _safe_admin_return_target(request.args.get("next"))
    if next_url:
        session["edubridge_admin_return"] = next_url
    else:
        session.pop("edubridge_admin_return", None)
    return oauth.google.authorize_redirect(callback_url)


@auth_bp.get("/google/callback")
def google_callback():
    try:
        token = oauth.google.authorize_access_token()
        userinfo = token.get("userinfo")
        if not userinfo:
            response = oauth.google.userinfo(token=token)
            userinfo = response.json()
    except Exception as error:
        # OAuth provider exceptions may include request details; keep terminal logs minimal.
        current_app.logger.error(
            "Google sign-in could not be completed (exception=%s).",
            type(error).__name__,
        )
        flash("We couldn't complete Google sign-in. Please try again.", "error")
        return redirect(url_for("auth.login"))

    google_sub = userinfo.get("sub")
    try:
        email = normalize_email(userinfo.get("email") or "")
    except InvalidEmail:
        email = ""
    if not google_sub or not email or userinfo.get("email_verified") is not True:
        flash("Google did not return a verified email address. Please try another account.", "error")
        return redirect(url_for("auth.login"))

    user = User.query.filter_by(google_sub=google_sub).first()
    if user is None:
        # Matching email is not proof that two authentication identities should
        # be merged. Account linking is intentionally not offered in Auth V2.
        email_owner = User.query.filter_by(email=email).first()
        if email_owner is not None:
            flash("That Google identity is not linked to this EduBridge account. Sign in using its current method.", "error")
            return redirect(url_for("auth.login"))
        provider_verified_at = datetime.now(timezone.utc)
        user = User(
            google_sub=google_sub,
            email=email,
            name=(userinfo.get("name") or email.split("@")[0])[:160],
            email_verified_at=provider_verified_at,
        )
        db.session.add(user)

    if user.is_suspended:
        session.clear()
        flash("This EduBridge account is suspended. Contact your college administrator for help.", "error")
        return redirect(url_for("auth.login"))

    previous_email = user.email
    user.google_sub = google_sub
    user.email = email
    user.email_verified_at = datetime.now(timezone.utc)
    if previous_email != email:
        # Tokens issued to a previous address must not authorize a new address.
        AuthenticationToken.query.filter_by(
            user_id=user.id,
            used_at=None,
        ).update(
            {"used_at": datetime.now(timezone.utc)},
            synchronize_session=False,
        )
    # Keep the display name a student edits in their profile after first sign-in.
    if not user.name:
        user.name = (userinfo.get("name") or email.split("@")[0])[:160]
    user.picture_url = userinfo.get("picture")
    user.last_login_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("We couldn't sign in or link that account. Use the existing sign-in method or contact support.", "error")
        return redirect(url_for("auth.login"))

    return_target = _safe_admin_return_target(session.get("edubridge_admin_return"))
    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    session["auth_version"] = user.auth_version
    flash(f"Welcome to EduBridge, {user.name.split()[0]}.", "success")
    if return_target:
        return redirect(return_target)
    return redirect(url_for("main.dashboard"))


@auth_bp.post("/logout")
@login_required
def logout():
    if not csrf_valid():
        flash("Your session could not be verified. Please try again.", "error")
        return redirect(url_for("main.dashboard"))
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("main.landing"))
