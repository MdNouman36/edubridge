import hashlib
import importlib
import json
import os
import re
import smtplib
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from app import app as module_application
from app import create_app
from app import _load_project_environment
import config as config_module
from extensions import db
from models import AuthenticationToken, AuthRateLimitBucket, User
from services.admin_auth import is_admin_user
from services.auth_email import AuthEmailDeliveryError, auth_email_ready, send_auth_email
from services.admin_control_migration import require_verified_backup_if_needed
from services.auth_v2_migration import auth_v2_schema_ready, migrate_auth_v2_database
from services.password_auth import (
    EMAIL_VERIFICATION,
    PASSWORD_RESET,
    hash_password,
    issue_auth_token,
    normalize_email,
    password_matches,
)
from sqlalchemy import create_engine, text


class EduBridgeAuthenticationV2Tests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "APP_ENV": "testing",
            "SECRET_KEY": "auth-v2-isolated-test-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": "test-client-id",
            "GOOGLE_CLIENT_SECRET": "test-client-secret",
            "ADMIN_EMAILS": ("admin@example.edu",),
            "AUTH_EMAIL_BACKEND": "smtp",
            "AUTH_PUBLIC_BASE_URL": "http://127.0.0.1:5000",
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": 587,
            "SMTP_USERNAME": "test-account@gmail.com",
            "SMTP_PASSWORD": "test-only-app-password",
            "SMTP_FROM_ADDRESS": "test-account@gmail.com",
            "SMTP_USE_TLS": True,
            "SMTP_USE_SSL": False,
            "AUTH_LOGIN_ACCOUNT_LIMIT": 10,
            "AUTH_LOGIN_IP_LIMIT": 60,
            "AUTH_REGISTER_EMAIL_LIMIT": 4,
            "AUTH_REGISTER_IP_LIMIT": 10,
            "AUTH_RESET_ACCOUNT_LIMIT": 4,
            "AUTH_RESET_IP_LIMIT": 12,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.outbox = []
        self.app.extensions["auth_email_sender"] = lambda recipient, subject, body: self.outbox.append(
            (recipient, subject, body)
        )
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def csrf(self, client=None, path="/auth/login", base_url=None):
        client = client or self.client
        response = client.get(path, base_url=base_url) if base_url else client.get(path)
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def post_csrf(self, client, path, data, get_path="/auth/login", base_url=None):
        data = dict(data)
        data["csrf_token"] = self.csrf(client, get_path, base_url=base_url)
        return client.post(path, data=data, base_url=base_url) if base_url else client.post(path, data=data)

    def capture_token(self, purpose=None):
        self.assertTrue(self.outbox)
        raw_token = re.search(r"#([A-Za-z0-9_-]{30,})", self.outbox[-1][2]).group(1)
        stored = AuthenticationToken.query.filter_by(token_hash=hashlib.sha256(raw_token.encode()).hexdigest()).one()
        if purpose:
            self.assertEqual(stored.purpose, purpose)
        return raw_token, stored

    def make_user(self, email="student@example.edu", *, password="correct horse battery staple", verified=True,
                  google_sub=None, suspended=False, name="Test Student"):
        user = User(
            google_sub=google_sub,
            email=normalize_email(email),
            name=name,
            password_hash=hash_password(password) if password is not None else None,
            email_verified_at=datetime.now(timezone.utc) if verified else None,
            auth_version=1,
            is_suspended=suspended,
        )
        db.session.add(user)
        db.session.commit()
        return user

    def register(self, *, email="New.Student@Example.EDU", name="New Student",
                 password="strong passphrase 123", confirmation="strong passphrase 123", client=None,
                 base_url=None):
        client = client or self.client
        return self.post_csrf(
            client,
            "/auth/register",
            {"email": email, "name": name, "password": password, "confirm_password": confirmation},
            "/auth/register",
            base_url=base_url,
        )

    def test_auth_email_links_use_configured_origin_not_request_host(self):
        response = self.register(email="host-check@example.edu", base_url="http://attacker.example")
        self.assertEqual(response.status_code, 202)
        self.assertIn("http://127.0.0.1:5000/auth/verify-email#", self.outbox[-1][2])
        self.assertNotIn("attacker.example", self.outbox[-1][2])

    def test_module_wsgi_application_and_factory_startup(self):
        self.assertTrue(callable(module_application))
        module_response = module_application.test_client().get("/auth/login")
        self.assertEqual(module_response.status_code, 200)
        factory_application = create_app({
            "TESTING": True,
            "SECRET_KEY": "factory-startup-test",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        })
        self.assertEqual(factory_application.test_client().get("/auth/register").status_code, 200)

    def test_project_dotenv_loader_loads_auth_email_configuration_from_explicit_file(self):
        with tempfile.TemporaryDirectory(prefix="edubridge-auth-env-") as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "AUTH_EMAIL_BACKEND=smtp\n"
                "AUTH_PUBLIC_BASE_URL=http://127.0.0.1:5001\n"
                "SMTP_HOST=smtp.gmail.com\n"
                "SMTP_PORT=587\n"
                "SMTP_USERNAME=test-account@gmail.com\n"
                "SMTP_PASSWORD=test-only-app-password\n"
                "SMTP_FROM_ADDRESS=test-account@gmail.com\n"
                "SMTP_USE_TLS=true\n"
                "SMTP_USE_SSL=false\n",
                encoding="utf-8",
            )
            env_keys = ("AUTH_EMAIL_BACKEND", "AUTH_PUBLIC_BASE_URL", "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_ADDRESS", "SMTP_USE_TLS", "SMTP_USE_SSL")
            with patch.dict(os.environ, {key: "" for key in env_keys}):
                _load_project_environment(env_file)
                self.assertEqual(os.environ.get("AUTH_EMAIL_BACKEND"), "smtp")
                self.assertEqual(os.environ.get("AUTH_PUBLIC_BASE_URL"), "http://127.0.0.1:5001")
                loaded_config = importlib.reload(config_module).Config
                self.assertEqual(loaded_config.AUTH_EMAIL_BACKEND, "smtp")
                self.assertEqual(loaded_config.AUTH_PUBLIC_BASE_URL, "http://127.0.0.1:5001")
                self.assertEqual(loaded_config.SMTP_HOST, "smtp.gmail.com")
                self.assertEqual(loaded_config.SMTP_PORT, 587)
                self.assertTrue(loaded_config.SMTP_USE_TLS)
                self.assertFalse(loaded_config.SMTP_USE_SSL)

    def test_registration_normalizes_email_hashes_password_and_stores_only_token_digest(self):
        response = self.register()
        self.assertEqual(response.status_code, 202)
        user = User.query.filter_by(email="new.student@example.edu").one()
        self.assertIsNone(user.google_sub)
        self.assertIsNone(user.email_verified_at)
        self.assertEqual(user.auth_version, 1)
        self.assertTrue(password_matches(user.password_hash, "strong passphrase 123"))
        self.assertNotEqual(user.password_hash, "strong passphrase 123")
        raw_token, token = self.capture_token(EMAIL_VERIFICATION)
        self.assertNotIn(raw_token, token.token_hash)
        self.assertEqual(len(token.token_hash), 64)
        self.assertEqual(self.outbox[-1][0], user.email)
        self.assertIn("http://127.0.0.1:5000/auth/verify-email#", self.outbox[-1][2])
        self.assertIsNone(user.ai_data_consent_at)

    def test_registration_verification_then_password_login_end_to_end(self):
        registration = self.register(email="verified-flow@example.edu")
        self.assertEqual(registration.status_code, 202)
        user = User.query.filter_by(email="verified-flow@example.edu").one()
        self.assertIsNone(user.email_verified_at)
        self.assertTrue(password_matches(user.password_hash, "strong passphrase 123"))

        denied_before_verification = self.post_csrf(
            self.client,
            "/auth/login",
            {"email": user.email, "password": "strong passphrase 123"},
        )
        self.assertEqual(denied_before_verification.status_code, 401)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

        raw_token, _token = self.capture_token(EMAIL_VERIFICATION)
        verified = self.post_csrf(
            self.client,
            "/auth/verify-email",
            {"token": raw_token},
            get_path="/auth/verify-email",
        )
        self.assertEqual(verified.status_code, 200)
        self.assertIsNotNone(db.session.get(User, user.id).email_verified_at)

        signed_in = self.post_csrf(
            self.client,
            "/auth/login",
            {"email": "VERIFIED-FLOW@EXAMPLE.EDU", "password": "strong passphrase 123"},
        )
        self.assertEqual(signed_in.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session.get("user_id"), user.id)
            self.assertEqual(session.get("auth_version"), db.session.get(User, user.id).auth_version)

    def test_local_mailpit_mode_is_loopback_only_and_uses_smtp_without_credentials(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "APP_ENV": "development",
            "AUTH_EMAIL_BACKEND": "smtp",
            "AUTH_PUBLIC_BASE_URL": "http://127.0.0.1:5001",
            "SMTP_HOST": "127.0.0.1",
            "SMTP_PORT": 1025,
            "SMTP_USERNAME": None,
            "SMTP_PASSWORD": None,
            "SMTP_FROM_ADDRESS": "edubridge@localhost",
            "SMTP_USE_TLS": False,
            "SMTP_USE_SSL": False,
        })
        self.assertTrue(auth_email_ready())
        with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            send_auth_email("capture@example.edu", "Verify", "local-only token")
        smtp_factory.assert_called_once_with("127.0.0.1", 1025, timeout=20)
        smtp.starttls.assert_not_called()
        smtp.login.assert_not_called()
        smtp.send_message.assert_called_once()
        self.assertEqual(smtp.send_message.call_args.args[0]["To"], "capture@example.edu")

        self.app.config["SMTP_HOST"] = "mailpit.example.net"
        self.assertFalse(auth_email_ready())
        self.app.config.update({"APP_ENV": "production", "SMTP_HOST": "127.0.0.1"})
        self.assertFalse(auth_email_ready())

    def test_local_mailpit_switch_overrides_only_smtp_and_fails_closed_in_production(self):
        env = {
            "APP_ENV": "development",
            "EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE": "1",
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": "587",
            "SMTP_USERNAME": "configured-gmail-user",
            "SMTP_PASSWORD": "configured-gmail-password",
            "SMTP_FROM_ADDRESS": "configured-gmail-user",
            "SMTP_USE_TLS": "true",
            "SMTP_USE_SSL": "false",
        }
        try:
            with patch.dict(os.environ, env):
                capture_config = importlib.reload(config_module).Config
                self.assertEqual(capture_config.AUTH_EMAIL_BACKEND, "smtp")
                self.assertEqual(capture_config.SMTP_HOST, "127.0.0.1")
                self.assertEqual(capture_config.SMTP_PORT, 1025)
                self.assertIsNone(capture_config.SMTP_USERNAME)
                self.assertIsNone(capture_config.SMTP_PASSWORD)
                self.assertEqual(capture_config.SMTP_FROM_ADDRESS, "edubridge@localhost")
                self.assertFalse(capture_config.SMTP_USE_TLS)
                self.assertFalse(capture_config.SMTP_USE_SSL)
            with patch.dict(os.environ, {**env, "APP_ENV": "production"}):
                with self.assertRaises(RuntimeError):
                    importlib.reload(config_module)
            with patch.dict(os.environ, {**env, "AUTH_EMAIL_BACKEND": "resend"}):
                resend_config = importlib.reload(config_module).Config
                self.assertEqual(resend_config.AUTH_EMAIL_BACKEND, "resend")
                self.assertEqual(resend_config.SMTP_HOST, "smtp.gmail.com")
        finally:
            with patch.dict(os.environ, {"EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE": ""}):
                importlib.reload(config_module)

    def test_duplicate_email_and_allowlisted_registration_do_not_create_or_link_accounts(self):
        existing = self.make_user("duplicate@example.edu", password=None, verified=False, google_sub="old-google-sub")
        response = self.register(email="DUPLICATE@example.edu")
        self.assertEqual(response.status_code, 202)
        duplicate_body = response.get_data(as_text=True)
        self.assertEqual(User.query.count(), 1)
        self.assertEqual(existing.google_sub, "old-google-sub")
        self.assertIsNone(existing.password_hash)

        new_response = self.register(email="new@example.edu")
        self.assertEqual(new_response.status_code, 202)
        self.assertEqual(new_response.get_data(as_text=True), duplicate_body)
        self.assertEqual(self.register(email="admin@example.edu").status_code, 202)
        self.assertEqual(User.query.count(), 2)
        self.assertFalse(is_admin_user(existing, self.app.config["ADMIN_EMAILS"]))

    def test_registration_validates_email_password_and_confirmation(self):
        invalid_email = self.register(email="bad email", password="strong passphrase 123")
        self.assertEqual(invalid_email.status_code, 400)
        weak_password = self.register(email="valid@example.edu", password="short", confirmation="short")
        self.assertEqual(weak_password.status_code, 400)
        mismatch = self.register(email="valid@example.edu", confirmation="a different passphrase")
        self.assertEqual(mismatch.status_code, 400)
        self.assertEqual(User.query.count(), 0)

    def test_password_login_requires_verified_email_and_valid_password(self):
        pending = self.make_user("pending@example.edu", verified=False)
        response = self.post_csrf(
            self.client, "/auth/login", {"email": pending.email, "password": "correct horse battery staple"}
        )
        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

        pending.email_verified_at = datetime.now(timezone.utc)
        db.session.commit()
        invalid = self.post_csrf(
            self.client, "/auth/login", {"email": pending.email, "password": "incorrect password value"}
        )
        self.assertEqual(invalid.status_code, 401)
        success = self.post_csrf(
            self.client, "/auth/login", {"email": pending.email, "password": "correct horse battery staple"}
        )
        self.assertEqual(success.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session.get("user_id"), pending.id)
            self.assertEqual(session.get("auth_version"), pending.auth_version)
            self.assertTrue(session.get("_permanent"))

    def test_verification_token_is_expiring_and_single_use(self):
        response = self.register()
        self.assertEqual(response.status_code, 202)
        raw_token, token = self.capture_token(EMAIL_VERIFICATION)
        accepted = self.post_csrf(
            self.client, "/auth/verify-email", {"token": raw_token}, "/auth/verify-email"
        )
        self.assertEqual(accepted.status_code, 200)
        user = db.session.get(User, token.user_id)
        self.assertIsNotNone(user.email_verified_at)
        replay = self.post_csrf(
            self.client, "/auth/verify-email", {"token": raw_token}, "/auth/verify-email"
        )
        self.assertEqual(replay.status_code, 400)

        expired_user = self.make_user("expired@example.edu", verified=False)
        expired_raw = issue_auth_token(
            expired_user,
            EMAIL_VERIFICATION,
            datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.session.commit()
        expired = self.post_csrf(
            self.client, "/auth/verify-email", {"token": expired_raw}, "/auth/verify-email"
        )
        self.assertEqual(expired.status_code, 400)
        self.assertIsNone(db.session.get(User, expired_user.id).email_verified_at)

    def test_resending_verification_replaces_previous_token_and_emits_a_working_link(self):
        self.assertEqual(self.register(email="resend@example.edu").status_code, 202)
        first_raw, first_record = self.capture_token(EMAIL_VERIFICATION)
        response = self.post_csrf(
            self.client,
            "/auth/verify/resend",
            {"email": "resend@example.edu", "password": "strong passphrase 123"},
            "/auth/verify/resend",
        )
        self.assertEqual(response.status_code, 202)
        second_raw, second_record = self.capture_token(EMAIL_VERIFICATION)
        self.assertNotEqual(first_raw, second_raw)
        self.assertEqual(self.outbox[-1][0], "resend@example.edu")
        self.assertIsNotNone(db.session.get(AuthenticationToken, first_record.id).used_at)
        verified = self.post_csrf(
            self.client,
            "/auth/verify-email",
            {"token": second_raw},
            "/auth/verify-email",
        )
        self.assertEqual(verified.status_code, 200)
        self.assertIsNotNone(db.session.get(User, second_record.user_id).email_verified_at)

    def test_passwordless_unverified_account_can_verify_and_set_a_password(self):
        password_account = self.make_user(
            "password-pending@example.edu", verified=False
        )
        rejected_password = self.post_csrf(
            self.client,
            "/auth/verify/resend",
            {"email": password_account.email, "password": "incorrect password"},
            "/auth/verify/resend",
        )
        self.assertEqual(rejected_password.status_code, 202)
        self.assertEqual(self.outbox, [])

        passwordless_user = self.make_user(
            "google-pending@example.edu", password=None, verified=False
        )
        resend = self.post_csrf(
            self.client,
            "/auth/verify/resend",
            {"email": passwordless_user.email, "password": ""},
            "/auth/verify/resend",
        )
        self.assertEqual(resend.status_code, 202)
        self.assertIn(b"does not confirm account existence or delivery", resend.data)
        verification_raw, verification_record = self.capture_token(EMAIL_VERIFICATION)
        self.assertEqual(self.outbox[-1][0], passwordless_user.email)

        verification = self.post_csrf(
            self.client,
            "/auth/verify-email",
            {"token": verification_raw},
            "/auth/verify-email",
        )
        self.assertEqual(verification.status_code, 200)
        verified_user = db.session.get(User, verification_record.user_id)
        self.assertIsNotNone(verified_user.email_verified_at)
        self.assertIsNone(verified_user.password_hash)

        reset_request = self.post_csrf(
            self.client,
            "/auth/forgot-password",
            {"email": passwordless_user.email},
            "/auth/forgot-password",
        )
        self.assertEqual(reset_request.status_code, 202)
        reset_raw, reset_record = self.capture_token(PASSWORD_RESET)
        self.assertEqual(self.outbox[-1][0], passwordless_user.email)
        password_update = self.post_csrf(
            self.client,
            "/auth/reset-password",
            {
                "token": reset_raw,
                "password": "a new strong passphrase 123",
                "confirm_password": "a new strong passphrase 123",
            },
            "/auth/reset-password",
        )
        self.assertEqual(password_update.status_code, 200)
        self.assertIsNotNone(db.session.get(AuthenticationToken, reset_record.id).used_at)

        login = self.post_csrf(
            self.client,
            "/auth/login",
            {"email": passwordless_user.email, "password": "a new strong passphrase 123"},
            "/auth/login",
        )
        self.assertEqual(login.status_code, 302)

    def test_password_reset_changes_hash_and_invalidates_existing_sessions(self):
        user = self.make_user()
        old_client = self.app.test_client()
        with old_client.session_transaction() as session:
            session["user_id"] = user.id
            session["auth_version"] = user.auth_version
        self.assertEqual(old_client.get("/workspace/profile").status_code, 200)

        request = self.post_csrf(
            self.client, "/auth/forgot-password", {"email": user.email}, "/auth/forgot-password"
        )
        self.assertEqual(request.status_code, 202)
        raw_token, token = self.capture_token(PASSWORD_RESET)
        self.assertEqual(self.outbox[-1][0], user.email)
        self.assertNotIn(raw_token, request.get_data(as_text=True))
        changed = self.post_csrf(
            self.client,
            "/auth/reset-password",
            {
                "token": raw_token,
                "password": "brand new secure passphrase",
                "confirm_password": "brand new secure passphrase",
            },
            "/auth/reset-password",
        )
        self.assertEqual(changed.status_code, 200)
        db.session.expire_all()
        user = db.session.get(User, user.id)
        self.assertEqual(user.auth_version, 2)
        self.assertTrue(password_matches(user.password_hash, "brand new secure passphrase"))
        self.assertFalse(password_matches(user.password_hash, "correct horse battery staple"))
        self.assertIsNotNone(db.session.get(AuthenticationToken, token.id).used_at)
        self.assertEqual(old_client.get("/workspace/profile").status_code, 302)
        replay = self.post_csrf(
            self.client,
            "/auth/reset-password",
            {
                "token": raw_token,
                "password": "another secure passphrase",
                "confirm_password": "another secure passphrase",
            },
            "/auth/reset-password",
        )
        self.assertEqual(replay.status_code, 400)

        expired_user = self.make_user("expired-reset@example.edu")
        expired_raw = issue_auth_token(
            expired_user,
            PASSWORD_RESET,
            datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.session.commit()
        expired = self.post_csrf(
            self.client,
            "/auth/reset-password",
            {
                "token": expired_raw,
                "password": "another secure passphrase",
                "confirm_password": "another secure passphrase",
            },
            "/auth/reset-password",
        )
        self.assertEqual(expired.status_code, 400)

    def test_google_verified_account_without_password_can_explicitly_set_one_by_email_token(self):
        user = self.make_user(
            "google-password-setup@example.edu",
            password=None,
            verified=True,
            google_sub="google-password-setup-sub",
        )
        requested = self.post_csrf(
            self.client,
            "/auth/forgot-password",
            {"email": user.email},
            "/auth/forgot-password",
        )
        self.assertEqual(requested.status_code, 202)
        raw_token, token = self.capture_token(PASSWORD_RESET)
        self.assertEqual(self.outbox[-1][0], user.email)
        result = self.post_csrf(
            self.client,
            "/auth/reset-password",
            {
                "token": raw_token,
                "password": "new explicit password 123",
                "confirm_password": "new explicit password 123",
            },
            "/auth/reset-password",
        )
        self.assertEqual(result.status_code, 200)
        db.session.expire_all()
        user = db.session.get(User, user.id)
        self.assertTrue(password_matches(user.password_hash, "new explicit password 123"))
        self.assertEqual(user.google_sub, "google-password-setup-sub")
        self.assertIsNotNone(db.session.get(AuthenticationToken, token.id).used_at)

    def test_suspended_accounts_cannot_log_in_or_continue_a_session(self):
        user = self.make_user("suspended@example.edu", suspended=True)
        response = self.post_csrf(
            self.client, "/auth/login", {"email": user.email, "password": "correct horse battery staple"}
        )
        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as session:
            session["user_id"] = user.id
            session["auth_version"] = user.auth_version
        blocked = self.client.get("/workspace/profile")
        self.assertEqual(blocked.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_csrf_is_required_and_login_is_rate_limited(self):
        response = self.client.post(
            "/auth/register",
            data={"email": "csrf@example.edu", "name": "No CSRF", "password": "strong passphrase 123", "confirm_password": "strong passphrase 123"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(User.query.count(), 0)

        self.app.config["AUTH_LOGIN_ACCOUNT_LIMIT"] = 1
        first = self.post_csrf(
            self.client, "/auth/login", {"email": "missing@example.edu", "password": "any password"}
        )
        second = self.post_csrf(
            self.client, "/auth/login", {"email": "missing@example.edu", "password": "any password"}
        )
        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 429)
        self.assertGreater(AuthRateLimitBucket.query.count(), 0)

    def test_registration_and_recovery_requests_are_rate_limited_and_missing_smtp_fails_closed(self):
        self.app.config["AUTH_REGISTER_IP_LIMIT"] = 1
        first_registration = self.register(email="first@example.edu")
        second_registration = self.register(email="second@example.edu")
        self.assertEqual(first_registration.status_code, 202)
        self.assertEqual(second_registration.status_code, 429)

        self.app.config["AUTH_RESET_IP_LIMIT"] = 1
        first_reset = self.post_csrf(
            self.client, "/auth/forgot-password", {"email": "missing-a@example.edu"}, "/auth/forgot-password"
        )
        second_reset = self.post_csrf(
            self.client, "/auth/forgot-password", {"email": "missing-b@example.edu"}, "/auth/forgot-password"
        )
        self.assertEqual(first_reset.status_code, 202)
        self.assertEqual(second_reset.status_code, 429)

        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "APP_ENV": "production",
            "AUTH_EMAIL_BACKEND": "smtp",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "AUTH_REGISTER_IP_LIMIT": 10,
            "SMTP_USERNAME": None,
            "SMTP_PASSWORD": None,
            "SMTP_FROM_ADDRESS": None,
        })
        unavailable = self.post_csrf(
            self.client,
            "/auth/register",
            {"email": "mail-unavailable@example.edu", "name": "No Delivery", "password": "strong passphrase 123", "confirm_password": "strong passphrase 123"},
            "/auth/register",
        )
        self.assertEqual(unavailable.status_code, 503)
        self.assertIn(b"No authentication email was sent", unavailable.data)
        self.assertIsNone(User.query.filter_by(email="mail-unavailable@example.edu").first())

    def test_console_backend_is_rejected_and_never_prints_authentication_links(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config["AUTH_EMAIL_BACKEND"] = "console"
        with patch("builtins.print") as console:
            response = self.register(email="no-console@example.edu")
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"AUTH_EMAIL_BACKEND=smtp", response.data)
        console.assert_not_called()
        self.assertIsNone(User.query.filter_by(email="no-console@example.edu").first())

    def test_configured_smtp_delivery_uses_server_configuration(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "APP_ENV": "production",
            "AUTH_EMAIL_BACKEND": "smtp",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": 587,
            "SMTP_USERNAME": "student@gmail.com",
            "SMTP_PASSWORD": "smtp-test-password",
            "SMTP_FROM_ADDRESS": "student@gmail.com",
            "SMTP_USE_TLS": True,
            "SMTP_USE_SSL": False,
            "SMTP_TIMEOUT_SECONDS": 20,
        })
        with self.assertLogs(self.app.logger, level="INFO") as delivery_logs:
            with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
                smtp = smtp_factory.return_value.__enter__.return_value
                send_auth_email("student@example.edu", "Verify", "one-time message")
        safe_log = " ".join(delivery_logs.output)
        self.assertIn("accepted by SMTP server", safe_log)
        for private_value in (
            "student@example.edu",
            "student@gmail.com",
            "smtp-test-password",
            "one-time message",
        ):
            self.assertNotIn(private_value, safe_log)
        smtp_factory.assert_called_once_with("smtp.gmail.com", 587, timeout=20)
        smtp.starttls.assert_called_once_with()
        smtp.login.assert_called_once_with("student@gmail.com", "smtp-test-password")
        smtp.send_message.assert_called_once()
        self.assertEqual(smtp.send_message.call_args.args[0]["To"], "student@example.edu")

    def test_gmail_smtp_routes_send_all_auth_messages_to_the_account_address(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "APP_ENV": "production",
            "AUTH_EMAIL_BACKEND": "smtp",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": 587,
            "SMTP_USERNAME": "test-sender@gmail.com",
            "SMTP_PASSWORD": "test-only-app-password",
            "SMTP_FROM_ADDRESS": "test-sender@gmail.com",
            "SMTP_USE_TLS": True,
            "SMTP_USE_SSL": False,
            "SMTP_TIMEOUT_SECONDS": 20,
        })
        with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value

            registration = self.register(email="Verify.User@External.Example")
            self.assertEqual(registration.status_code, 202)

            pending = self.make_user("Resend.User@Different.Example", verified=False)
            resend = self.post_csrf(
                self.client,
                "/auth/verify/resend",
                {"email": "RESEND.USER@DIFFERENT.EXAMPLE", "password": "correct horse battery staple"},
                "/auth/verify/resend",
            )
            self.assertEqual(resend.status_code, 202)

            account = self.make_user("Reset.User@Another.Example", verified=True)
            reset = self.post_csrf(
                self.client,
                "/auth/forgot-password",
                {"email": "RESET.USER@ANOTHER.EXAMPLE"},
                "/auth/forgot-password",
            )
            self.assertEqual(reset.status_code, 202)

        smtp_factory.assert_called_with("smtp.gmail.com", 587, timeout=20)
        self.assertEqual(smtp_factory.call_count, 3)
        self.assertEqual(smtp.starttls.call_count, 3)
        self.assertEqual(smtp.login.call_count, 3)
        self.assertEqual(smtp.send_message.call_count, 3)
        messages = [call.args[0] for call in smtp.send_message.call_args_list]
        self.assertEqual([message["To"] for message in messages], [
            "verify.user@external.example",
            pending.email,
            account.email,
        ])
        self.assertIn("https://edubridge.example.edu/auth/verify-email#", messages[0].get_content())
        self.assertIn("https://edubridge.example.edu/auth/reset-password#", messages[2].get_content())

    def test_resend_backend_sends_verification_resend_and_reset_to_account_email(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "AUTH_EMAIL_BACKEND": "resend",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "RESEND_API_KEY": "re_test_secret_value",
            "RESEND_FROM_ADDRESS": "EduBridge <auth@verified.example.edu>",
            "AUTH_EMAIL_TIMEOUT_SECONDS": 7,
        })
        response = MagicMock()
        response.__enter__.return_value.status = 202

        with patch("services.auth_email.urlopen", return_value=response) as send_request:
            registered = self.register(email="Registration.User@External.Example")
            self.assertEqual(registered.status_code, 202)

            pending = self.make_user("Verification.User@Different.Example", verified=False)
            resent = self.post_csrf(
                self.client,
                "/auth/verify/resend",
                {"email": "VERIFICATION.USER@DIFFERENT.EXAMPLE", "password": "correct horse battery staple"},
                "/auth/verify/resend",
            )
            self.assertEqual(resent.status_code, 202)

            account = self.make_user("Reset.User@Another.Example", verified=True)
            reset = self.post_csrf(
                self.client,
                "/auth/forgot-password",
                {"email": "RESET.USER@ANOTHER.EXAMPLE"},
                "/auth/forgot-password",
            )
            self.assertEqual(reset.status_code, 202)

        self.assertEqual(send_request.call_count, 3)
        requests = [call.args[0] for call in send_request.call_args_list]
        payloads = [json.loads(request.data.decode("utf-8")) for request in requests]
        self.assertTrue(all(request.full_url == "https://api.resend.com/emails" for request in requests))
        self.assertTrue(all(request.get_method() == "POST" for request in requests))
        self.assertTrue(all(request.get_header("Authorization") == "Bearer re_test_secret_value" for request in requests))
        self.assertTrue(all(call.kwargs["timeout"] == 7 for call in send_request.call_args_list))
        self.assertEqual(payloads[0]["to"], ["registration.user@external.example"])
        self.assertEqual(payloads[1]["to"], [pending.email])
        self.assertEqual(payloads[2]["to"], [account.email])
        self.assertEqual(payloads[0]["from"], "EduBridge <auth@verified.example.edu>")
        self.assertIn("https://edubridge.example.edu/auth/verify-email#", payloads[0]["text"])
        self.assertIn("https://edubridge.example.edu/auth/reset-password#", payloads[2]["text"])

    def test_resend_backend_requires_api_key_and_sender(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "AUTH_EMAIL_BACKEND": "resend",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "RESEND_API_KEY": None,
            "RESEND_FROM_ADDRESS": "EduBridge <auth@verified.example.edu>",
        })
        self.assertFalse(auth_email_ready())
        self.app.config.update({
            "RESEND_API_KEY": "re_test_secret_value",
            "RESEND_FROM_ADDRESS": None,
        })
        self.assertFalse(auth_email_ready())
        self.app.config["RESEND_FROM_ADDRESS"] = "EduBridge <auth@verified.example.edu>"
        self.assertTrue(auth_email_ready())

    def test_resend_provider_errors_are_safe_and_not_reported_as_delivery(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "AUTH_EMAIL_BACKEND": "resend",
            "AUTH_PUBLIC_BASE_URL": "https://edubridge.example.edu",
            "RESEND_API_KEY": "re_test_secret_value",
            "RESEND_FROM_ADDRESS": "EduBridge <auth@verified.example.edu>",
        })
        account = self.make_user("resend-failure@example.net", verified=True)
        provider_error = HTTPError(
            "https://api.resend.com/emails",
            503,
            "private response contains re_test_secret_value",
            None,
            None,
        )
        with patch("services.auth_email.urlopen", side_effect=provider_error):
            with self.assertLogs(self.app.logger, level="ERROR") as logs:
                response = self.post_csrf(
                    self.client,
                    "/auth/forgot-password",
                    {"email": account.email},
                    "/auth/forgot-password",
                )

        output = "".join(logs.output)
        self.assertEqual(response.status_code, 202)
        self.assertIn("does not confirm account existence or delivery", response.get_data(as_text=True))
        self.assertIn("backend=resend", output)
        self.assertIn("status=503", output)
        self.assertNotIn("re_test_secret_value", output)
        self.assertNotIn("private response", output)
        self.assertNotIn("resend-failure@example.net", output)

    def test_smtp_authentication_and_connection_failures_hide_credentials_and_tokens(self):
        self.app.extensions.pop("auth_email_sender")
        self.app.config.update({
            "AUTH_EMAIL_BACKEND": "smtp",
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": 587,
            "SMTP_USERNAME": "smtp-user-secret",
            "SMTP_PASSWORD": "smtp-password-secret",
            "SMTP_FROM_ADDRESS": "student@example.edu",
            "SMTP_USE_TLS": True,
            "SMTP_USE_SSL": False,
        })
        smtp_auth_error = smtplib.SMTPAuthenticationError(535, b"private smtp password")
        with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
            smtp_factory.return_value.__enter__.return_value.login.side_effect = smtp_auth_error
            with self.assertLogs(self.app.logger, level="ERROR") as auth_logs:
                with self.assertRaises(AuthEmailDeliveryError):
                    send_auth_email("student@example.edu", "Verify", "private raw-token")
        smtp_factory.return_value.__enter__.return_value.send_message.assert_not_called()
        self.assertIn("SMTPAuthenticationError", "".join(auth_logs.output))
        for secret in ("smtp-password-secret", "private smtp password", "private raw-token"):
            self.assertNotIn(secret, "".join(auth_logs.output))

        with patch("services.auth_email.smtplib.SMTP", side_effect=OSError("connection includes private details")):
            with self.assertLogs(self.app.logger, level="ERROR") as connection_logs:
                with self.assertRaises(AuthEmailDeliveryError):
                    send_auth_email("student@example.edu", "Verify", "private connection-token")
        self.assertIn("OSError", "".join(connection_logs.output))
        for secret in ("connection includes private details", "private connection-token", "smtp-password-secret"):
            self.assertNotIn(secret, "".join(connection_logs.output))

        with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
            smtp_factory.return_value.__enter__.return_value.starttls.side_effect = (
                smtplib.SMTPServerDisconnected("private peer disconnect detail")
            )
            with self.assertLogs(self.app.logger, level="ERROR") as disconnect_logs:
                with self.assertRaises(AuthEmailDeliveryError):
                    send_auth_email("student@example.edu", "Verify", "private disconnect-token")
        self.assertIn("phase=starttls", "".join(disconnect_logs.output))
        self.assertIn("SMTPServerDisconnected", "".join(disconnect_logs.output))
        for secret in ("private peer disconnect detail", "private disconnect-token", "smtp-password-secret"):
            self.assertNotIn(secret, "".join(disconnect_logs.output))

        with patch("services.auth_email.smtplib.SMTP") as smtp_factory:
            smtp_factory.return_value.__enter__.return_value.send_message.side_effect = (
                smtplib.SMTPRecipientsRefused({"student@example.edu": (550, b"private delivery detail")})
            )
            with self.assertLogs(self.app.logger, level="ERROR") as delivery_logs:
                with self.assertRaises(AuthEmailDeliveryError):
                    send_auth_email("student@example.edu", "Verify", "private delivery-token")
        self.assertIn("SMTPRecipientsRefused", "".join(delivery_logs.output))
        for secret in ("private delivery detail", "private delivery-token", "smtp-password-secret"):
            self.assertNotIn(secret, "".join(delivery_logs.output))

    def test_failed_email_workflows_do_not_claim_delivery(self):
        def failing_sender(*_args):
            raise OSError("smtp credential must stay private")

        self.app.extensions["auth_email_sender"] = failing_sender
        registration = self.register(email="delivery-failure@example.edu")
        self.assertEqual(registration.status_code, 202)
        self.assertIn(b"does not confirm delivery", registration.data)
        self.assertNotIn(b"Email sent", registration.data)
        unverified_user = User.query.filter_by(email="delivery-failure@example.edu").one()
        self.assertIsNone(unverified_user.email_verified_at)
        self.assertTrue(password_matches(unverified_user.password_hash, "strong passphrase 123"))
        login = self.post_csrf(
            self.client,
            "/auth/login",
            {"email": unverified_user.email, "password": "strong passphrase 123"},
        )
        self.assertEqual(login.status_code, 401)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)
        self.assertNotIn("smtp credential must stay private", registration.get_data(as_text=True))

        user = self.make_user("reset-delivery@example.edu", verified=True)
        response = self.post_csrf(
            self.client,
            "/auth/forgot-password",
            {"email": user.email},
            "/auth/forgot-password",
        )
        self.assertEqual(response.status_code, 202)
        self.assertIn(b"does not confirm account existence or delivery", response.data)
        self.assertNotIn(b"Email sent", response.data)

    def test_google_subject_login_continues_and_matching_email_does_not_auto_link(self):
        google_user = self.make_user(
            "google@example.edu", password=None, verified=False, google_sub="existing-google-sub"
        )
        userinfo = {
            "sub": "existing-google-sub",
            "email": "google@example.edu",
            "email_verified": True,
            "name": "Google Student",
            "picture": "https://example.edu/avatar.png",
        }
        with patch("routes.auth.oauth.google.authorize_access_token", return_value={"userinfo": userinfo}):
            success = self.client.get("/auth/google/callback")
        self.assertEqual(success.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session.get("user_id"), google_user.id)
            self.assertEqual(session.get("auth_version"), google_user.auth_version)
        self.assertIsNotNone(db.session.get(User, google_user.id).email_verified_at)

        local_user = self.make_user("local@example.edu", google_sub=None)
        second_client = self.app.test_client()
        matching_email = dict(userinfo, sub="unlinked-google-sub", email=local_user.email)
        with patch("routes.auth.oauth.google.authorize_access_token", return_value={"userinfo": matching_email}):
            denied = second_client.get("/auth/google/callback")
        self.assertEqual(denied.status_code, 302)
        db.session.expire_all()
        self.assertIsNone(db.session.get(User, local_user.id).google_sub)
        self.assertEqual(User.query.count(), 2)

    def test_password_registration_never_grants_allowlisted_admin_access(self):
        response = self.register(email="admin@example.edu")
        self.assertEqual(response.status_code, 202)
        self.assertIsNone(User.query.filter_by(email="admin@example.edu").first())
        student_response = self.register(email="ordinary@example.edu")
        self.assertEqual(student_response.status_code, 202)
        student = User.query.filter_by(email="ordinary@example.edu").one()
        self.assertFalse(is_admin_user(student, self.app.config["ADMIN_EMAILS"]))

    def test_logout_is_post_only_and_csrf_protected(self):
        user = self.make_user()
        with self.client.session_transaction() as session:
            session["user_id"] = user.id
            session["auth_version"] = user.auth_version
        self.assertEqual(self.client.get("/auth/logout").status_code, 405)
        bad = self.client.post("/auth/logout", data={"csrf_token": "incorrect"})
        self.assertEqual(bad.status_code, 302)
        token = self.csrf(self.client, "/workspace/profile")
        good = self.client.post("/auth/logout", data={"csrf_token": token})
        self.assertEqual(good.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)


class EduBridgeAuthenticationMigrationTests(unittest.TestCase):
    def _create_legacy_database(self, path):
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript("""
            CREATE TABLE users (
                id INTEGER NOT NULL,
                google_sub VARCHAR(255) NOT NULL,
                email VARCHAR(320) NOT NULL,
                name VARCHAR(160) NOT NULL,
                picture_url VARCHAR(2048),
                created_at DATETIME NOT NULL,
                last_login_at DATETIME NOT NULL,
                ai_data_consent_at DATETIME,
                ai_data_consent_version VARCHAR(32),
                is_suspended BOOLEAN NOT NULL DEFAULT 0,
                PRIMARY KEY (id),
                UNIQUE (google_sub),
                UNIQUE (email)
            );
            CREATE INDEX ix_users_email ON users (email);
            CREATE TABLE student_profiles (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                course VARCHAR(160)
            );
            CREATE TABLE assistant_conversations (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title VARCHAR(120) NOT NULL
            );
            CREATE TABLE assistant_request_events (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                requested_at DATETIME NOT NULL
            );
            CREATE TABLE scholarship_change_proposals (
                id INTEGER PRIMARY KEY,
                status VARCHAR(24) NOT NULL
            );
        """)
        for user_id in (2, 8, 19):
            connection.execute(
                "INSERT INTO users (id, google_sub, email, name, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, f"google-{user_id}", f"student-{user_id}@example.edu", f"Student {user_id}", "2026-01-01", "2026-01-01"),
            )
        for profile_id, user_id in ((1, 2), (2, 8)):
            connection.execute("INSERT INTO student_profiles VALUES (?, ?, ?)", (profile_id, user_id, "Engineering"))
        for row_id in range(1, 5):
            user_id = (2, 8, 19, 2)[row_id - 1]
            connection.execute("INSERT INTO assistant_conversations VALUES (?, ?, ?)", (row_id, user_id, f"Conversation {row_id}"))
            connection.execute("INSERT INTO assistant_request_events VALUES (?, ?, ?)", (row_id, user_id, "2026-01-01"))
        connection.executemany(
            "INSERT INTO scholarship_change_proposals VALUES (?, ?)",
            [(row_id, "pending") for row_id in range(1, 85)],
        )
        connection.commit()
        connection.close()

    def _snapshot(self, connection):
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        snapshot = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = [row[1] for row in connection.execute(f"PRAGMA table_info({quoted})")]
            order = ", ".join(f'"{column}"' for column in columns)
            snapshot[table] = connection.execute(f"SELECT * FROM {quoted} ORDER BY {order}").fetchall()
        return snapshot

    def test_migration_is_idempotent_and_preserves_ids_relationships_and_records(self):
        with tempfile.TemporaryDirectory(prefix="edubridge-auth-v2-") as directory:
            database = Path(directory) / "auth_v2_test.sqlite3"
            self._create_legacy_database(database)
            with sqlite3.connect(database) as connection:
                before = self._snapshot(connection)
            self.assertEqual(len(before["users"]), 3)
            self.assertEqual(len(before["student_profiles"]), 2)
            self.assertEqual(len(before["assistant_conversations"]), 4)
            self.assertEqual(len(before["assistant_request_events"]), 4)
            self.assertEqual(len(before["scholarship_change_proposals"]), 84)

            self.assertTrue(migrate_auth_v2_database(database))
            self.assertTrue(migrate_auth_v2_database(database))
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertTrue(auth_v2_schema_ready(connection))
                after = self._snapshot(connection)
                user_columns = {row[1]: row for row in connection.execute("PRAGMA table_info(users)")}
                self.assertEqual(user_columns["google_sub"][3], 0)
                self.assertEqual(user_columns["password_hash"][3], 0)
                after_user_columns = [row[1] for row in connection.execute("PRAGMA table_info(users)")]
            for table, rows in before.items():
                if table == "users":
                    self.assertEqual(rows, [row[:len(rows[0])] for row in after[table]])
                    self.assertEqual(
                        [row[0] for row in rows],
                        [row[after_user_columns.index("id")] for row in after[table]],
                    )
                else:
                    self.assertEqual(rows, after[table], table)
            self.assertEqual(len(after["authentication_tokens"]), 0)
            self.assertEqual(len(after["auth_rate_limit_buckets"]), 0)

    def test_pending_auth_v2_schema_requires_verified_backup_before_startup_changes(self):
        with tempfile.TemporaryDirectory(prefix="edubridge-auth-backup-gate-") as directory:
            root = Path(directory)
            database = root / "legacy.sqlite3"
            engine = create_engine(f"sqlite:///{database}")
            with engine.begin() as connection:
                connection.execute(text(
                    "CREATE TABLE users (id INTEGER PRIMARY KEY, google_sub VARCHAR(255) NOT NULL, "
                    "email VARCHAR(320) NOT NULL, is_suspended BOOLEAN NOT NULL DEFAULT 0)"
                ))
                connection.execute(text(
                    "CREATE TABLE admin_audit_events (id INTEGER PRIMARY KEY, actor_email VARCHAR(320), action VARCHAR(100))"
                ))
                connection.execute(text("CREATE TABLE catalog_sync_state (id INTEGER PRIMARY KEY)"))
                connection.execute(text("CREATE TABLE scholarship_source_records (id INTEGER PRIMARY KEY)"))
                connection.execute(text("CREATE TABLE catalog_sync_runs (id INTEGER PRIMARY KEY)"))
                connection.execute(text(
                    "CREATE TABLE scholarship_change_proposals (id INTEGER PRIMARY KEY, duplicate_proposal_ids JSON)"
                ))
            manifest = root / "backup_manifest.json"
            with self.assertRaisesRegex(RuntimeError, "verified backup"):
                require_verified_backup_if_needed(engine, manifest)
            with engine.connect() as connection:
                columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(users)")}
            self.assertNotIn("password_hash", columns)
            engine.dispose()

    def test_partial_auth_tables_fail_closed_without_altering_legacy_users(self):
        with tempfile.TemporaryDirectory(prefix="edubridge-auth-partial-") as directory:
            database = Path(directory) / "partial.sqlite3"
            self._create_legacy_database(database)
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE authentication_tokens (id INTEGER PRIMARY KEY, user_id INTEGER)")
                before_ids = connection.execute("SELECT id FROM users ORDER BY id").fetchall()
                with self.assertRaisesRegex(RuntimeError, "incomplete authentication_tokens"):
                    migrate_auth_v2_database(database)
                after_ids = connection.execute("SELECT id FROM users ORDER BY id").fetchall()
                user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
            self.assertEqual(before_ids, after_ids)
            self.assertNotIn("password_hash", user_columns)


if __name__ == "__main__":
    unittest.main()
