# EduBridge project demonstration (6 minutes)

Use the local app with your own Google account, profile, and current scholarship source links. The app does not include demo students, seeded student activity, or fake dashboard statistics. Do not show `.env` or expose student personal details on a projector.

## 0:00–0:35 — Introduction

“EduBridge brings scholarship discovery, profile-based rule comparisons, saved opportunities, and application planning into one student workspace. It guides students to official sources, but it does not approve or submit applications.”

## 0:35–1:05 — Sign in

Open `http://127.0.0.1:5000`, select **Get started**, and sign in with Google. Point out the verified-email requirement and the protected workspace.

## 1:05–1:45 — Student profile

Open **My profile**. Show the completion checklist and explain that profile fields are stored privately in SQLite. Enter or review only your own details, then save. Do not project income, category, or disability fields unless you intend to.

## 1:45–2:25 — Scholarship discovery

Open **Scholarship explorer**. Search for “Pragati” and apply an education-level or deadline filter. Open one detail page. Distinguish the official NSP application portal from the information guideline and explain that the catalog is small and not exhaustive.

## 2:25–3:15 — Eligibility checker

Open **Eligibility checker**. Explain that the rule service is deterministic and compares only catalogued criteria. Show one likely profile match and one potential/ineligible result. Point out unresolved provider checks, guideline dates, and the statement that official providers make final decisions.

## 3:15–3:50 — Save an opportunity

Return to Explorer or the detail page and save a scholarship. Open **Saved scholarships** and show that the bookmark is tied to the signed-in account.

## 3:50–4:35 — Application tracker

Add the scholarship to the tracker. Set a status such as **Preparing Documents** and, if appropriate, add a deadline. Explain that the tracker records the student's own progress and never sends anything to the scholarship provider.

## 4:35–5:35 — Gemini assistant

Ask “What documents should I prepare?” or “How can I apply?” Show the answer and catalog-backed source cards. Explain that relevant catalog/profile comparison context is sent server-side to Gemini, while API keys stay server-side and tracker notes/application references are not sent. If no key is configured, show the setup state rather than inventing a response.

## 5:35–6:15 — Dashboard and close

Return to **Dashboard**. Point out counts derived from this account's real records, recent saved opportunities, tracker activity, and upcoming deadlines. Close by reiterating that EduBridge helps students organize and understand official information; providers decide eligibility and awards.
