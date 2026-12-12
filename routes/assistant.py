from datetime import datetime, timedelta, timezone
import re

from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template, request, url_for

from extensions import db
from models import AssistantConversation, AssistantMessage, AssistantRequestEvent
from routes.auth import csrf_valid, login_required
from routes.student_workflow import AI_DATA_CONSENT_VERSION
from services.assistant_context import build_assistant_context, conversation_history
from services.assistant_service import (
    AssistantConfigurationError,
    AssistantProviderError,
    assistant_is_configured,
    generate_reply,
)


assistant_bp = Blueprint("assistant", __name__)
MAX_MESSAGE_LENGTH = 2000
HISTORY_PAGE_LIMIT = 30


def _normalized_source_name(value):
    return " ".join(re.sub(r"[^\\w]+", " ", str(value or "").casefold()).split())




def _consume_request_quota(user_id):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=1)
    retention_cutoff = now - timedelta(days=1)
    AssistantRequestEvent.query.filter(
        AssistantRequestEvent.user_id == user_id,
        AssistantRequestEvent.requested_at < retention_cutoff,
    ).delete(synchronize_session=False)
    recent_count = AssistantRequestEvent.query.filter(
        AssistantRequestEvent.user_id == user_id,
        AssistantRequestEvent.requested_at >= cutoff,
    ).count()
    limit = current_app.config.get("AI_REQUESTS_PER_MINUTE", 8)
    if recent_count >= limit:
        db.session.commit()
        return False
    db.session.add(AssistantRequestEvent(user_id=user_id, requested_at=now))
    db.session.commit()
    return True


@assistant_bp.get("/workspace/assistant")
@login_required
def chat_page():
    conversation = None
    conversation_key = request.args.get("conversation", "").strip()
    if conversation_key:
        try:
            conversation_id = int(conversation_key)
        except ValueError:
            abort(404)
        conversation = AssistantConversation.query.filter_by(
            id=conversation_id,
            user_id=g.current_user.id,
        ).first_or_404()

    conversations = AssistantConversation.query.filter_by(user_id=g.current_user.id).order_by(
        AssistantConversation.updated_at.desc(), AssistantConversation.id.desc()
    ).limit(HISTORY_PAGE_LIMIT).all()
    return render_template(
        "assistant.html",
        conversation=conversation,
        conversations=conversations,
        history=conversation.messages if conversation else [],
        assistant_configured=assistant_is_configured(current_app.config),
        message_limit=MAX_MESSAGE_LENGTH,
    )


@assistant_bp.post("/workspace/assistant")
@login_required
def send_message():
    if not csrf_valid():
        return jsonify({"error": "Your chat session could not be verified. Reload and try again."}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Send a chat message to continue."}), 400
    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Enter a message before sending."}), 400
    message = message.strip()
    if len(message) > MAX_MESSAGE_LENGTH:
        return jsonify({"error": f"Messages can be up to {MAX_MESSAGE_LENGTH} characters."}), 400

    if (
        not g.current_user.ai_data_consent_at
        or g.current_user.ai_data_consent_version != AI_DATA_CONSENT_VERSION
    ):
        return jsonify({
            "error": "Please review and accept the AI privacy notice in Settings before using the assistant.",
            "consent_required": True,
        }), 403

    conversation = None
    conversation_key = data.get("conversation_id")
    if conversation_key not in (None, ""):
        try:
            conversation_id = int(conversation_key)
        except (TypeError, ValueError):
            return jsonify({"error": "That conversation could not be found."}), 404
        conversation = AssistantConversation.query.filter_by(
            id=conversation_id,
            user_id=g.current_user.id,
        ).first()
        if conversation is None:
            return jsonify({"error": "That conversation could not be found."}), 404

    if not assistant_is_configured(current_app.config):
        return jsonify({"error": "The scholarship assistant is not configured yet. Add GEMINI_API_KEY and GEMINI_MODEL to the project .env, then restart EduBridge."}), 503
    if not _consume_request_quota(g.current_user.id):
        return jsonify({"error": "You have reached the short-term chat limit. Please wait a minute and try again."}), 429

    history = conversation_history(conversation)
    context = build_assistant_context(g.current_user, message, history)
    try:
        answer = generate_reply(
            current_app.config,
            message=message,
            history=history,
            context=context,
        )
    except AssistantConfigurationError as error:
        return jsonify({"error": str(error)}), 503
    except AssistantProviderError as error:
        return jsonify({"error": str(error)}), 502

    now = datetime.now(timezone.utc)
    if conversation is None:
        title = " ".join(message.split())
        if len(title) > 117:
            title = title[:117].rstrip() + "…"
        conversation = AssistantConversation(user_id=g.current_user.id, title=title or "New conversation")
        db.session.add(conversation)
        db.session.flush()

    # Context selection already limits sources to relevant catalog records.
    # Do not require Gemini to repeat the exact catalog title in its answer.
    sources = context.get("sources", [])[:6]
    db.session.add_all([
        AssistantMessage(conversation_id=conversation.id, role="user", content=message),
        AssistantMessage(conversation_id=conversation.id, role="assistant", content=answer, sources=sources),
    ])
    conversation.updated_at = now
    db.session.commit()
    return jsonify({
        "conversation_id": conversation.id,
        "title": conversation.title,
        "answer": answer,
        "sources": sources,
        "created_at": now.isoformat(),
    })


@assistant_bp.post("/workspace/assistant/<int:conversation_id>/delete")
@login_required
def delete_conversation(conversation_id):
    if not csrf_valid():
        return jsonify({"error": "Your chat session could not be verified. Reload and try again."}), 400
    conversation = AssistantConversation.query.filter_by(
        id=conversation_id,
        user_id=g.current_user.id,
    ).first_or_404()
    db.session.delete(conversation)
    db.session.commit()
    return redirect(url_for("assistant.chat_page"))
