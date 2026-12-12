"""Authenticated SMTP adapter for account verification and recovery messages."""

from email.message import EmailMessage
import http.client
import json
import smtplib
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from flask import current_app


class AuthEmailUnavailable(RuntimeError):
    pass


class AuthEmailDeliveryError(RuntimeError):
    pass


def auth_email_ready(config=None):
    config = config or current_app.config
    if current_app.extensions.get("auth_email_sender"):
        return True
    backend = str(config.get("AUTH_EMAIL_BACKEND") or "").strip().lower()
    base_url = str(config.get("AUTH_PUBLIC_BASE_URL") or "").strip()
    parsed_base_url = urlsplit(base_url)
    public_origin_ready = (
        parsed_base_url.scheme in {"http", "https"}
        and bool(parsed_base_url.netloc)
        and not parsed_base_url.username
        and not parsed_base_url.password
        and not parsed_base_url.query
        and not parsed_base_url.fragment
        and (str(config.get("APP_ENV") or "development").lower() != "production"
             or parsed_base_url.scheme == "https")
    )
    if not public_origin_ready:
        return False
    if backend == "resend":
        return bool(
            str(config.get("RESEND_API_KEY") or "").strip()
            and str(config.get("RESEND_FROM_ADDRESS") or "").strip()
        )
    if backend != "smtp":
        return False
    host = str(config.get("SMTP_HOST") or "").strip().lower().rstrip(".")
    username = str(config.get("SMTP_USERNAME") or "").strip()
    password = str(config.get("SMTP_PASSWORD") or "")
    sender = str(config.get("SMTP_FROM_ADDRESS") or "").strip()
    if not host or not sender:
        return False
    if bool(username) != bool(password):
        return False
    if config.get("SMTP_USE_SSL") and config.get("SMTP_USE_TLS"):
        return False

    if not username:
        # Safe manual testing through a local SMTP catcher such as Mailpit only.
        # Never allow unauthenticated SMTP except loopback and its capture ports.
        return (
            str(config.get("APP_ENV") or "development").lower() in {"development", "testing"}
            and host in {"localhost", "127.0.0.1", "::1"}
            and int(config.get("SMTP_PORT", 587)) in {1025, 2525}
            and not config.get("SMTP_USE_TLS")
            and not config.get("SMTP_USE_SSL")
        )
    return True


def send_auth_email(recipient, subject, body):
    """Send through the configured adapter; never expose message contents in production logs."""
    config = current_app.config
    injected_sender = current_app.extensions.get("auth_email_sender")
    if injected_sender:
        try:
            injected_sender(recipient, subject, body)
        except Exception as error:
            current_app.logger.error(
                "Authentication email test adapter failed (exception=%s).",
                type(error).__name__,
            )
            raise AuthEmailDeliveryError("Email delivery failed.") from None
        return

    if not auth_email_ready(config):
        raise AuthEmailUnavailable("Authentication email delivery is not configured.")

    backend = str(config.get("AUTH_EMAIL_BACKEND") or "").strip().lower()
    if backend == "resend":
        payload = json.dumps({
            "from": config["RESEND_FROM_ADDRESS"],
            "to": [recipient],
            "subject": subject,
            "text": body,
        }).encode("utf-8")
        api_request = Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {config['RESEND_API_KEY']}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(api_request, timeout=config.get("AUTH_EMAIL_TIMEOUT_SECONDS", 10)) as response:
                status = getattr(response, "status", None)
                if status is None or not 200 <= status < 300:
                    current_app.logger.error(
                        "Authentication email delivery failed (backend=resend, phase=request, status=%s).",
                        status if isinstance(status, int) else "invalid",
                    )
                    raise AuthEmailDeliveryError("Email delivery failed.")
        except AuthEmailDeliveryError:
            raise
        except HTTPError as error:
            current_app.logger.error(
                "Authentication email delivery failed (backend=resend, phase=request, status=%s).",
                error.code,
            )
            raise AuthEmailDeliveryError("Email delivery failed.") from None
        except (URLError, TimeoutError, OSError, http.client.HTTPException) as error:
            current_app.logger.error(
                "Authentication email delivery failed (backend=resend, phase=request, exception=%s).",
                type(error).__name__,
            )
            raise AuthEmailDeliveryError("Email delivery failed.") from None
        except Exception as error:
            current_app.logger.error(
                "Authentication email delivery failed (backend=resend, phase=request, exception=%s).",
                type(error).__name__,
            )
            raise AuthEmailDeliveryError("Email delivery failed.") from None
        return

    message = EmailMessage()
    message["From"] = config["SMTP_FROM_ADDRESS"]
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    timeout = config.get("SMTP_TIMEOUT_SECONDS", 10)
    phase = "connect"
    try:
        if config.get("SMTP_USE_SSL"):
            with smtplib.SMTP_SSL(
                config["SMTP_HOST"],
                config.get("SMTP_PORT", 465),
                timeout=timeout,
            ) as client:
                if config.get("SMTP_USERNAME"):
                    phase = "authentication"
                    client.login(config["SMTP_USERNAME"], config["SMTP_PASSWORD"])
                phase = "send"
                client.send_message(message)
        else:
            with smtplib.SMTP(
                config["SMTP_HOST"],
                config.get("SMTP_PORT", 587),
                timeout=timeout,
            ) as client:
                phase = "ehlo"
                client.ehlo()
                if config.get("SMTP_USE_TLS", True):
                    phase = "starttls"
                    client.starttls()
                    phase = "ehlo_after_tls"
                    client.ehlo()
                if config.get("SMTP_USERNAME"):
                    phase = "authentication"
                    client.login(config["SMTP_USERNAME"], config["SMTP_PASSWORD"])
                phase = "send"
                client.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        current_app.logger.error(
            "Authentication email delivery failed (phase=%s, exception=%s).",
            phase,
            type(error).__name__,
        )
        raise AuthEmailDeliveryError("Email delivery failed.") from None
    current_app.logger.info(
        "Authentication email accepted by SMTP server (backend=smtp)."
    )
