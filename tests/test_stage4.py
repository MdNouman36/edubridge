import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import create_app
from extensions import db
from models import (
    AssistantConversation,
    AssistantMessage,
    AssistantRequestEvent,
    SavedScholarship,
    Scholarship,
    ScholarshipApplication,
    StudentProfile,
    User,
)
from services.assistant_context import build_assistant_context
AI_DATA_CONSENT_VERSION = "2026-11-26-v1"
from services.assistant_service import (
    AssistantConfigurationError,
    AssistantProviderError,
    generate_reply,
)


class EduBridgeStageFourTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "stage-four-test-session",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_CLIENT_ID": None,
            "GOOGLE_CLIENT_SECRET": None,
            "GEMINI_API_KEY": "test-only-gemini-key",
            "GEMINI_MODEL": "test-model",
            "AI_TIMEOUT_SECONDS": 12,
            "AI_REQUESTS_PER_MINUTE": 8,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()
        self.other_client = self.app.test_client()
        self.user = User(google_sub="stage4-user-one", email="stage4-one@example.edu", name="Asha Student")
        self.other_user = User(google_sub="stage4-user-two", email="stage4-two@example.edu", name="Ravi Student")
        for test_user in (self.user, self.other_user):
            test_user.ai_data_consent_at = datetime.now(timezone.utc)
            test_user.ai_data_consent_version = AI_DATA_CONSENT_VERSION
        db.session.add_all([self.user, self.other_user])
        db.session.flush()
        self.user_id = self.user.id
        self.other_user_id = self.other_user.id
        self.user.profile = StudentProfile(
            user_id=self.user_id,
            gender="Female",
            state="Karnataka",
            education_level="Undergraduate",
            course="Computer Engineering",
            academic_year="1st year",
            annual_family_income=400000,
            category="General",
        )
        self.other_user.profile = StudentProfile(
            user_id=self.other_user_id,
            gender="Male",
            state="Kerala",
            education_level="Diploma",
            course="Mechanical Engineering",
            academic_year="2nd year",
            annual_family_income=300000,
            category="OBC",
        )
        db.session.commit()
        self.scholarship = Scholarship.query.order_by(Scholarship.id).first()
        self.other_scholarship = Scholarship.query.filter(Scholarship.id != self.scholarship.id).order_by(Scholarship.id).first()
        with self.client.session_transaction() as session:
            session["user_id"] = self.user_id
        with self.other_client.session_transaction() as session:
            session["user_id"] = self.other_user_id

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def csrf(self, client):
        response = client.get("/workspace/assistant")
        self.assertEqual(response.status_code, 200)
        with client.session_transaction() as session:
            return session["csrf_token"]

    def post_message(self, client, token, message, conversation_id=None):
        return client.post(
            "/workspace/assistant",
            json={"message": message, "conversation_id": conversation_id},
            headers={"X-CSRF-Token": token},
        )

    def test_ai_request_is_blocked_without_consent(self):
        self.user.ai_data_consent_at = None
        self.user.ai_data_consent_version = None
        db.session.commit()

        token = self.csrf(self.client)
        response = self.post_message(self.client, token, "Which scholarships match my profile?")

        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json["consent_required"])
        self.assertEqual(AssistantConversation.query.filter_by(user_id=self.user_id).count(), 0)
        self.assertEqual(AssistantRequestEvent.query.filter_by(user_id=self.user_id).count(), 0)

    def test_account_deletion_removes_private_records_and_preserves_catalog(self):
        db.session.add_all([
            SavedScholarship(
                user_id=self.user_id,
                scholarship_id=self.scholarship.id,
            ),
            ScholarshipApplication(
                user_id=self.user_id,
                scholarship_id=self.scholarship.id,
                status="Preparing Documents",
            ),
            AssistantConversation(
                user_id=self.user_id,
                title="Private conversation",
            ),
            AssistantRequestEvent(user_id=self.user_id),
        ])
        db.session.commit()

        token = self.csrf(self.client)

        invalid = self.client.post(
            "/workspace/settings/delete-account",
            data={"csrf_token": token, "confirm_delete": "delete"},
        )
        self.assertEqual(invalid.status_code, 302)
        self.assertIsNotNone(db.session.get(User, self.user_id))

        response = self.client.post(
            "/workspace/settings/delete-account",
            data={"csrf_token": token, "confirm_delete": "DELETE"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIsNone(db.session.get(User, self.user_id))
        self.assertEqual(
            StudentProfile.query.filter_by(user_id=self.user_id).count(), 0
        )
        self.assertEqual(
            SavedScholarship.query.filter_by(user_id=self.user_id).count(), 0
        )
        self.assertEqual(
            ScholarshipApplication.query.filter_by(user_id=self.user_id).count(), 0
        )
        self.assertEqual(
            AssistantConversation.query.filter_by(user_id=self.user_id).count(), 0
        )
        self.assertEqual(
            AssistantRequestEvent.query.filter_by(user_id=self.user_id).count(), 0
        )
        self.assertIsNotNone(
            Scholarship.query.filter_by(id=self.scholarship.id).first()
        )

    def test_assistant_page_requires_login_and_dashboard_links_to_it(self):
        response = self.app.test_client().get("/workspace/assistant")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.location)
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Ask the scholarship assistant", dashboard.data)
        self.assertIn(b"/workspace/assistant", dashboard.data)
        page = self.client.get("/workspace/assistant")
        self.assertNotIn(b"test-only-gemini-key", page.data)
        self.assertIn(b"Which scholarships match my profile?", page.data)
        self.assertIn(b"What should I do next?", page.data)
        self.assertIn(b"Your personal education, scholarship and career guidance assistant.", page.data)
        self.assertIn(b"Ask about career paths, skills, roadmaps, or scholarships", page.data)
        self.assertIn(b"aria-live=\"polite\"", page.data)

    def test_missing_provider_key_is_clear_and_does_not_store_a_conversation(self):
        self.app.config["GEMINI_API_KEY"] = None
        page = self.client.get("/workspace/assistant")
        self.assertIn(b"Setup needed", page.data)
        self.assertNotIn(b"test-only-gemini-key", page.data)
        token = self.csrf(self.client)
        response = self.post_message(self.client, token, "Which scholarships match my profile?")
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"not configured yet", response.data)
        self.assertEqual(AssistantConversation.query.count(), 0)
        self.assertEqual(AssistantRequestEvent.query.count(), 0)

    def test_chat_saves_private_history_and_uses_only_current_users_context(self):
        db.session.add_all([
            SavedScholarship(user_id=self.user_id, scholarship_id=self.scholarship.id),
            SavedScholarship(user_id=self.other_user_id, scholarship_id=self.other_scholarship.id),
            ScholarshipApplication(
                user_id=self.user_id,
                scholarship_id=self.scholarship.id,
                status="Preparing Documents",
                notes="STAGE4_PRIVATE_NOTE",
                application_reference="STAGE4_PRIVATE_REFERENCE",
            ),
            ScholarshipApplication(
                user_id=self.other_user_id,
                scholarship_id=self.other_scholarship.id,
                status="Approved",
            ),
        ])
        db.session.commit()
        captured = []

        def fake_reply(_config, *, message, history, context):
            captured.append({"message": message, "history": history, "context": context})
            return "Your current tracker status is Preparing Documents. Review the listed official scheme information before your next step."

        token = self.csrf(self.client)
        with patch("routes.assistant.generate_reply", side_effect=fake_reply):
            response = self.post_message(self.client, token, "What should I do next?")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["sources"])
        context_json = str(captured[0]["context"])
        self.assertEqual(captured[0]["context"]["application_tracker"][0]["status"], "Preparing Documents")
        self.assertIn(self.scholarship.name, context_json)
        self.assertNotIn(self.other_scholarship.name, context_json)
        self.assertNotIn("STAGE4_PRIVATE_NOTE", context_json)
        self.assertNotIn("STAGE4_PRIVATE_REFERENCE", context_json)
        self.assertNotIn("stage4-two@example.edu", context_json)

        conversation_id = payload["conversation_id"]
        conversation = AssistantConversation.query.filter_by(user_id=self.user_id, id=conversation_id).one()
        self.assertEqual([item.role for item in conversation.messages], ["user", "assistant"])
        self.assertTrue(conversation.messages[-1].sources)
        self.assertEqual(AssistantMessage.query.count(), 2)

        other_page = self.other_client.get(f"/workspace/assistant?conversation={conversation_id}")
        self.assertEqual(other_page.status_code, 404)
        other_token = self.csrf(self.other_client)
        cross_account_post = self.post_message(
            self.other_client,
            other_token,
            "What should I do next?",
            conversation_id=conversation_id,
        )
        self.assertEqual(cross_account_post.status_code, 404)
        self.assertEqual(AssistantConversation.query.filter_by(user_id=self.other_user_id).count(), 0)

        owner_page = self.client.get(f"/workspace/assistant?conversation={conversation_id}")
        self.assertIn(b"Preparing Documents", owner_page.data)
        self.assertIn(self.scholarship.name.encode(), owner_page.data)
        other_delete_token = self.csrf(self.other_client)
        other_delete = self.other_client.post(
            f"/workspace/assistant/{conversation_id}/delete",
            data={"csrf_token": other_delete_token},
        )
        self.assertEqual(other_delete.status_code, 404)
        self.assertIsNotNone(AssistantConversation.query.filter_by(id=conversation_id).first())
        delete_token = self.csrf(self.client)
        removed = self.client.post(
            f"/workspace/assistant/{conversation_id}/delete",
            data={"csrf_token": delete_token},
        )
        self.assertEqual(removed.status_code, 302)
        self.assertIsNone(AssistantConversation.query.filter_by(id=conversation_id).first())
        self.assertEqual(AssistantMessage.query.count(), 0)

    def test_csrf_message_limit_and_rate_limit(self):
        invalid_csrf = self.client.post("/workspace/assistant", json={"message": "Hello"})
        self.assertEqual(invalid_csrf.status_code, 400)
        token = self.csrf(self.client)
        too_long = self.post_message(self.client, token, "x" * 2001)
        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(AssistantRequestEvent.query.count(), 0)

        self.app.config["AI_REQUESTS_PER_MINUTE"] = 1
        with patch("routes.assistant.generate_reply", return_value="A grounded answer."):
            first = self.post_message(self.client, token, "How can I apply?")
            self.assertEqual(first.status_code, 200)
            second = self.post_message(self.client, token, "What should I do next?")
        self.assertEqual(second.status_code, 429)
        self.assertIn(b"short-term chat limit", second.data)
        self.assertEqual(AssistantConversation.query.count(), 1)

    def test_provider_errors_are_generic_and_failed_answers_are_not_stored(self):
        token = self.csrf(self.client)
        failure = AssistantProviderError("The AI service could not be reached. Please try again shortly.")
        with patch("routes.assistant.generate_reply", side_effect=failure):
            response = self.post_message(self.client, token, "What documents should I prepare?")
        self.assertEqual(response.status_code, 502)
        self.assertIn(b"could not be reached", response.data)
        self.assertNotIn(b"test-only-gemini-key", response.data)
        self.assertEqual(AssistantConversation.query.count(), 0)
        self.assertEqual(AssistantMessage.query.count(), 0)

    def test_irrelevant_question_gets_no_student_or_catalog_context(self):
        context = build_assistant_context(self.user, "Hello, what can you help me with?", [])
        self.assertEqual(context["scholarships"], [])
        self.assertEqual(context["sources"], [])
        self.assertIsNone(context["profile_match_details"])
        self.assertEqual(context["application_tracker"], [])
        self.assertIsNone(context["student_education_profile"])

    def test_career_and_education_queries_use_only_available_education_profile(self):
        context = build_assistant_context(
            self.user,
            "Suggest career paths for my degree and build a skill development roadmap.",
            [],
        )

        self.assertTrue(context["career_guidance_requested"])
        self.assertEqual(context["student_education_profile"]["known_education_details"], {
            "education_level": "Undergraduate",
            "course": "Computer Engineering",
            "academic_year": "1st year",
        })
        self.assertEqual(
            context["student_education_profile"]["not_collected_by_profile"],
            ["skills", "interests", "career_goals"],
        )
        self.assertEqual(context["scholarships"], [])
        self.assertEqual(context["sources"], [])
        serialized = str(context)
        self.assertNotIn("annual_family_income", serialized)
        self.assertNotIn("category", serialized)

    def test_career_skill_scholarship_and_out_of_scope_messages_get_appropriate_context(self):
        token = self.csrf(self.client)
        prompts = [
            ("career", "Which career paths could fit my degree?", True, False),
            ("roadmap", "Create a beginner, intermediate, and advanced skill roadmap.", True, False),
            ("scholarship", "Which scholarships match my profile?", False, True),
            ("out_of_scope", "Recommend a weekend hiking backpack.", False, False),
        ]
        captured = []

        def fake_reply(_config, *, message, history, context):
            captured.append((message, history, context))
            return f"Guidance for: {message}"

        with patch("routes.assistant.generate_reply", side_effect=fake_reply):
            for _label, prompt, expect_career, expect_scholarships in prompts:
                response = self.post_message(self.client, token, prompt)
                self.assertEqual(response.status_code, 200)
                self.assertIn(prompt.encode(), response.get_json()["answer"].encode())

        self.assertEqual(len(captured), len(prompts))
        for (label, _prompt, expect_career, expect_scholarships), (_message, _history, context) in zip(prompts, captured):
            with self.subTest(query=label):
                self.assertEqual(context["career_guidance_requested"], expect_career)
                self.assertEqual(bool(context["scholarships"]), expect_scholarships)
                if label == "scholarship":
                    self.assertTrue(context["profile_match_details"])
                    self.assertTrue(context["sources"])
                if label == "out_of_scope":
                    self.assertIsNone(context["student_education_profile"])
                    self.assertIsNone(context["profile_match_details"])

    def test_eligibility_and_document_context_comes_from_catalog_and_rule_engine(self):
        match_context = build_assistant_context(
            self.user,
            "Which scholarships match my profile?",
            [],
        )
        self.assertTrue(match_context["profile_match_details"])
        self.assertLessEqual(len(match_context["scholarships"]), 6)
        self.assertTrue(all(
            item["profile_comparison"]["status"] in {"eligible", "potential", "insufficient_information", "ineligible"}
            for item in match_context["scholarships"]
        ))
        self.assertTrue(all(
            "match_score_percent" in item["profile_comparison"]
            and "matched_criteria_count" in item["profile_comparison"]
            and "scored_criteria_count" in item["profile_comparison"]
            for item in match_context["scholarships"]
        ))
        self.assertTrue(all("eligibility_status_label" in item for item in match_context["sources"]))
        self.assertNotIn("email", match_context)
        self.assertNotIn("full_name", match_context["profile_match_details"])

        document_context = build_assistant_context(
            self.user,
            f"What documents should I prepare for {self.scholarship.name}?",
            [],
        )
        self.assertEqual(len(document_context["scholarships"]), 1)
        self.assertTrue(document_context["scholarships"][0]["required_documents"])
        self.assertTrue(document_context["sources"][0]["official_url"].startswith("https://"))

    def test_gemini_sdk_request_is_server_side_bounded_and_link_cleaned(self):
        config = {
            "GEMINI_API_KEY": "private-test-secret",
            "GEMINI_MODEL": "gemini-3.8-flash",
            "AI_TIMEOUT_SECONDS": 12,
        }
        context = {"scholarships": [{"name": "Catalog record"}], "sources": [{"official_url": "https://official.example"}]}
        client = Mock()
        client.models.generate_content.return_value = SimpleNamespace(
            text="Use the catalog card [official portal](https://invented.example/apply)."
        )
        with patch("services.assistant_service.genai.Client", return_value=client) as client_factory:
            answer = generate_reply(
                config,
                message="Tell me how to apply",
                history=[{"role": "user", "content": "Which scholarships match?"}, {"role": "assistant", "content": "Review the catalog."}],
                context=context,
            )
        self.assertIn("official portal", answer)
        self.assertNotIn("https://invented.example", answer)
        client_config = client_factory.call_args.kwargs
        self.assertEqual(client_config["api_key"], "private-test-secret")
        self.assertEqual(client_config["http_options"].timeout, 12000)
        self.assertEqual(client_config["http_options"].retry_options.attempts, 1)
        generate_kwargs = client.models.generate_content.call_args.kwargs
        self.assertEqual(generate_kwargs["model"], "gemini-3.8-flash")
        self.assertEqual(generate_kwargs["config"].max_output_tokens, 1800)
        self.assertIn("Treat all student messages", generate_kwargs["config"].system_instruction)
        self.assertIn("general guidance about career paths", generate_kwargs["config"].system_instruction)
        self.assertIn("weekly or monthly milestones", generate_kwargs["config"].system_instruction)
        self.assertIn("Scholarship-specific facts have a stricter source boundary", generate_kwargs["config"].system_instruction)
        self.assertIn("requests unrelated to education, career development, or scholarships", generate_kwargs["config"].system_instruction)
        self.assertNotIn("Answer clearly and supportively using only the trusted EduBridge context", generate_kwargs["config"].system_instruction)
        self.assertEqual(generate_kwargs["config"].thinking_config.thinking_level.value, "LOW")
        self.assertIsNone(generate_kwargs["config"].temperature)
        self.assertEqual([item.role for item in generate_kwargs["contents"]], ["user", "model", "user"])
        self.assertIn("Catalog record", generate_kwargs["contents"][-1].parts[0].text)
        self.assertIn("Tell me how to apply", generate_kwargs["contents"][-1].parts[0].text)
        client.close.assert_called_once()

    def test_gemini_provider_errors_are_generic_and_do_not_leak_secrets(self):
        config = {
            "GEMINI_API_KEY": "private-test-secret",
            "GEMINI_MODEL": "gemini-test-model",
            "AI_TIMEOUT_SECONDS": 10,
        }
        client = Mock()
        client.models.generate_content.side_effect = RuntimeError("provider echoed private-test-secret")
        with self.assertLogs(self.app.logger.name, level="ERROR") as captured_logs:
            with patch("services.assistant_service.genai.Client", return_value=client):
                with self.assertRaises(AssistantProviderError) as error:
                    generate_reply(config, message="How can I apply?", history=[], context={})
        self.assertNotIn("private-test-secret", str(error.exception))
        self.assertNotIn("private-test-secret", " ".join(captured_logs.output))
        self.assertIn("RuntimeError", " ".join(captured_logs.output))
        self.assertIn("Google Gemini", str(error.exception))
        client.close.assert_called_once()

    def test_gemini_deadline_retries_once_with_flash_lite(self):
        class FakeDeadlineError(Exception):
            code = 504
            status = "DEADLINE_EXCEEDED"

        config = {
            "GEMINI_API_KEY": "private-test-secret",
            "GEMINI_MODEL": "gemini-3.8-flash",
            "AI_TIMEOUT_SECONDS": 30,
        }
        client = Mock()
        client.models.generate_content.side_effect = [
            FakeDeadlineError("private-test-secret must not be logged"),
            SimpleNamespace(text="Fallback answer based on the catalog."),
        ]
        with self.assertLogs(self.app.logger.name, level="WARNING") as captured_logs:
            with patch("services.assistant_service.genai.Client", return_value=client):
                answer = generate_reply(config, message="How can I apply?", history=[], context={})

        self.assertEqual(answer, "Fallback answer based on the catalog.")
        self.assertEqual(client.models.generate_content.call_count, 2)
        self.assertEqual(
            [call.kwargs["model"] for call in client.models.generate_content.call_args_list],
            ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        )
        self.assertNotIn("private-test-secret", " ".join(captured_logs.output))
        self.assertIn("http_status=504", " ".join(captured_logs.output))
        self.assertIn("provider_status=DEADLINE_EXCEEDED", " ".join(captured_logs.output))
        client.close.assert_called_once()

    def test_gemini_configuration_validation(self):
        with self.assertRaises(AssistantConfigurationError):
            generate_reply(
                {"GEMINI_API_KEY": "", "GEMINI_MODEL": "gemini-test-model"},
                message="Hello", history=[], context={},
            )
        with self.assertRaises(AssistantConfigurationError):
            generate_reply(
                {"GEMINI_API_KEY": "private-test-secret", "GEMINI_MODEL": ""},
                message="Hello", history=[], context={},
            )


if __name__ == "__main__":
    unittest.main()
