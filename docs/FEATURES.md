# VINXA Features Demo Guide (20 Seconds Each)

## 1. Hinglish / Multilingual Support
1. Open **Settings** (`/settings`) → set **Output Language** to **Hinglish (Roman script)** and save.
2. On **Dashboard** (`/dashboard`), select **Language: Hinglish** (or **Auto (Multi)**) when sending a bot.
3. Open **Hinglish pgvector Sync** → Deepgram uses `language=multi`, and summaries/emails/chat respond in Hinglish while preserving names (`Anchal`, `Rohan`), numbers (`500ms`, `2026`), and tech terms (`pgvector`, `HNSW`).

## 2. Meeting Health Score
1. Open **Dashboard** (`/dashboard`) → see the **Health XX/100** badge on each meeting card.
2. Click any completed meeting → open the **Summary** tab → inspect the **Meeting Health** panel showing all 6 sub-scores (Participation Balance entropy, Overlap/Interruption, Decisions Made, Action Items Quality, Unanswered Questions, Length vs Agenda) and plain-language coaching tips.

## 3. Unanswered Questions
1. Open any completed meeting (e.g., **Hinglish pgvector Sync**) → go to the **Summary** tab.
2. View the **Unanswered Questions** card listing each unresolved question with asker name, quote, and clickable timestamp jump.
3. Check the **Emails** tab → **Unanswered Questions** is automatically included in participant follow-up drafts.

## 4. PII Redaction Toggle
1. Enable globally in **Settings** (`/settings`) → check **Enable global PII redaction** (and optionally **Keep encrypted original**), or toggle **PII Redact** directly in a meeting's header.
2. Any phone number, email, card number, Aadhaar, or PAN is masked (`[PHONE]`, `[EMAIL]`, `[CARD]`, `[AADHAAR]`, `[PAN]`) **before** embeddings and LLM calls, while plain numbers (`2024`, `500ms`) remain untouched.
