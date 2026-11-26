from datetime import datetime, timezone
from functools import wraps
import hmac

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from app import oauth
from extensions import db

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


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


@auth_bp.get("/login")
def login():
    if g.current_user:
        return redirect(url_for("main.dashboard"))
    return render_template("login.html", google_configured=bool(
        current_app.config.get("GOOGLE_CLIENT_ID") and current_app.config.get("GOOGLE_CLIENT_SECRET")
    ))


@auth_bp.get("/google")
def google_login():
    if not (current_app.config.get("GOOGLE_CLIENT_ID") and current_app.config.get("GOOGLE_CLIENT_SECRET")):
        flash("Google sign-in is not configured yet. Follow the setup steps in README.md, then restart EduBridge.", "warning")
        return redirect(url_for("auth.login"))
    callback_url = url_for("auth.google_callback", _external=True)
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
    email = (userinfo.get("email") or "").strip().lower()
    if not google_sub or not email or userinfo.get("email_verified") is not True:
        flash("Google did not return a verified email address. Please try another account.", "error")
        return redirect(url_for("auth.login"))

    from models import User

    user = User.query.filter_by(google_sub=google_sub).first()
    if user is None:
        user = User.query.filter_by(email=email).first()
    if user is None:
        user = User(google_sub=google_sub, email=email, name=(userinfo.get("name") or email.split("@")[0])[:160])
        db.session.add(user)

    user.google_sub = google_sub
    user.email = email
    # Keep the display name a student edits in their profile after first sign-in.
    if not user.name:
        user.name = (userinfo.get("name") or email.split("@")[0])[:160]
    user.picture_url = userinfo.get("picture")
    user.last_login_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("We couldn't link that Google account. Try signing in again.", "error")
        return redirect(url_for("auth.login"))

    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    flash(f"Welcome to EduBridge, {user.name.split()[0]}.", "success")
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
