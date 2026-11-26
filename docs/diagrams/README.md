# EduBridge Academic Diagram Pack

This pack documents the implemented EduBridge Flask application. The diagrams were prepared from the current models, routes, services, and scholarship catalog; they describe the existing behavior rather than a proposed design.

## Diagram index

| Diagram | Editable source and PNG | Purpose | Suggested report placement |
|---|---|---|---|
| System architecture | [system_architecture.drawio](system_architecture.drawio) · [system_architecture.png](system_architecture.png) | Shows the browser, Flask routes, services, eligibility engine, local catalog, SQLite, Google OIDC, Gemini, and direct student access to catalog links. | Chapter 3: System Design / Architecture |
| Entity relationship diagram | [er_diagram.drawio](er_diagram.drawio) · [er_diagram.png](er_diagram.png) | Shows the eight SQLAlchemy entities, their modeled attributes, keys, constraints, foreign keys, and cardinalities. | Chapter 4: Database Design |
| DFD Level 0 | [dfd_level0.drawio](dfd_level0.drawio) · [dfd_level0.png](dfd_level0.png) | Sets the system boundary and shows the student, Google OIDC, Gemini, and student-opened official scholarship portals. | Chapter 3: System Context / Data Flow |
| DFD Level 1 | [dfd_level1.drawio](dfd_level1.drawio) · [dfd_level1.png](dfd_level1.png) | Summarizes authentication, profile, discovery, eligibility, saved items, tracking, and assistant processes with their stores and external services. | Chapter 3: Functional Design / Data Flow |
| DFD Level 2: eligibility | [dfd_level2_eligibility.drawio](dfd_level2_eligibility.drawio) · [dfd_level2_eligibility.png](dfd_level2_eligibility.png) | Decomposes profile/catalog loading, rule comparison, conflict and unknown handling, informational status assignment, and result rendering. | Chapter 4: Eligibility Algorithm / Process Design |
| DFD Level 2: Gemini assistant | [dfd_level2_assistant.drawio](dfd_level2_assistant.drawio) · [dfd_level2_assistant.png](dfd_level2_assistant.png) | Decomposes request validation, account-scoped context selection, bounded conversation history, Gemini generation, safe handling, and persistence. | Chapter 4: AI Assistant Design / Data Privacy |
| UML use case diagram | [use_case_diagram.drawio](use_case_diagram.drawio) · [use_case_diagram.png](use_case_diagram.png) | Shows student use cases and the Google OIDC and Gemini service interactions. | Chapter 3: Requirements / UML Models |

## Editing and exporting

Each .drawio file is an editable diagrams.net document. Open diagrams.net (web or desktop), choose **File → Open From → Device**, and select a .drawio file from this folder. Edit shapes, connectors, labels, and colors in the canvas, then save the source file.

To export an image, choose **File → Export As → PNG**. Use a scale of 2× or higher for report printing, keep the page crop enabled, and include the diagram title. The supplied PNG files are already high-resolution exports for direct use in reports and presentations.

## Source fidelity and interpretation

The ERD contains these actual entities: User, StudentProfile, Scholarship, SavedScholarship, ScholarshipApplication, AssistantConversation, AssistantMessage, and AssistantRequestEvent. The relationship lines follow the foreign keys and uniqueness constraints in models.py. The existing instance/edubridge.sqlite3 schema was also inspected in read-only mode; its eight tables, columns, and foreign keys match the ERD. No database row contents were read. A profile is optional for a user and unique per user; saved scholarships and application records connect users and scholarships through their own tables. An assistant message belongs to a conversation, so its user ownership is inherited through that conversation. There is no direct user-to-scholarship foreign key.

The D0 label in the Level 1 DFD means the local data/scholarships.json seed file. It is not a database entity. DFD store labels D1–D7 are diagram identifiers, not application table names; D6 groups the actual assistant_conversations and assistant_messages tables, while D7 refers to assistant_request_events.

The application validates and loads scholarship data from the local JSON catalog into the scholarships table. It does not fetch scholarship records live from provider websites. Official catalog URLs are opened directly by the student's browser; the official portals are not server-side data feeds in this implementation.

Eligibility results are computed for display and are not written to a results table. The eligibility labels communicate a comparison against catalog rules and do not constitute an award decision. The application tracker stores the student's own progress and does not submit applications to providers. Gemini requests are server-side and use the selected context for the current request; conversation history is account-scoped. Rate-limit events contain the user reference and request timestamp. Settings has no persisted preferences table, so the ERD does not show a settings entity.

## Source files reviewed

- app.py, config.py, and models.py
- routes/auth.py, routes/main.py, routes/workspace.py, routes/student_workflow.py, and routes/assistant.py
- services/eligibility.py, services/scholarship_service.py, services/application_tracking.py, services/assistant_context.py, and services/assistant_service.py
- data/scholarships.json
- instance/edubridge.sqlite3 (read-only schema inspection only)
- Relevant templates and static frontend assets for the browser interaction layer

## Modeling assumptions

- Cardinalities are derived from actual non-null, unique, and foreign-key declarations. A user may exist without a profile; each related profile, saved item, application, conversation, and request event belongs to one user. Messages belong to one conversation.
- The Level 1 DFD groups conversation and message history as a single logical store for readability, while the ERD lists their separate database tables.
- Google OIDC, Gemini, and official scholarship portals are shown as external actors/services. Official portal links are destinations opened by the student, not integrations that feed data into EduBridge.
