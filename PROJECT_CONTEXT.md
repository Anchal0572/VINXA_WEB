# VINXA — Project Context

## Overview
**VINXA** is an AI meeting-notes platform for teams (Hackathon — Web Track).  
**Reference products:** Fireflies.ai, Recall.ai.

We work **phase by phase** (one phase at a time; do not build future phases unless asked). Every phase must be tested, verified with command output shown, and documented. When external API keys are needed, request them from the user.

---

## Product Goal
A bot joins any **Google Meet**, **Zoom**, or **Microsoft Teams** meeting from a meeting link, fetches the transcript with accurate speaker names (**speaker diarization is the MAIN feature**), handles **overlapping speech** well, stores everything, and delivers a personalised experience:
- Meeting summaries & action items
- **RAG chat** that answers *"which meeting had what conversation"* with exact citations (`meeting + speaker + timestamp`)
- **Personalised follow-up emails** per participant

---

## Judging Focus
1. Bot joins a meeting and the transcript is fetched.
2. Efficient and accurate retrieval, especially with overlapping speakers.
3. Out-of-the-box ideas.
4. Personalised experience.

---

## Tech Stack (Locked — do not change without asking)
- **Monorepo structure:**
  - `/backend`: Python 3.11, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, `httpx`, `redis` + RQ or Arq worker
  - `/frontend`: Next.js 14 App Router, TypeScript, Tailwind CSS, `shadcn/ui`
  - `/infra`: `docker-compose`
- **Database:** PostgreSQL 16 with `pgvector` extension and built-in full-text search (`tsvector`)
- **Queue / Cache:** Redis
- **Meeting Bot & Raw Transcript:** Recall.ai API (primary). Transcription provider through Recall: Deepgram (default) or AssemblyAI. Everything provider-specific must sit behind an interface so it can be swapped.
- **LLM & Embeddings:** Provider-agnostic wrapper controlled by env vars (`LLM_PROVIDER = gemini | openai | anthropic`). Default: `gemini`.
- **Email:** Resend
- **Auth:** Email + password with JWT (hashed passwords, `httpOnly` cookie).

---

## Architecture Flow
```text
Meeting link
  -> Create Recall bot
  -> Recall webhooks (status, participant events, real-time transcript chunks)
  -> Backend ingestion endpoint (idempotent, signature-verified)
  -> Redis queue
  -> Worker normalises transcript (merge partials, map speakers, detect overlap)
  -> Save in Postgres
  -> After meeting ends: summary + action items (LLM)
  -> Chunk + embed -> pgvector
  -> Personalised follow-up emails (Resend)
  -> User chats with RAG over all meetings (with meeting + speaker + timestamp citations)
```

---

## Coding Rules
- Typed code, small modules, clear folder structure, docstrings on public functions.
- All secrets from `.env`; always create and maintain `.env.example`.
- Every external API (Recall, LLM, Resend, STT) gets its own client class and a **MOCK mode** (`MOCK_MODE=true`) using local sample data so development/testing works without credits.
- Every phase must include tests for its core logic (`pytest` on backend) and a short **"How to run / verify"** section in `README.md`.
- Idempotent webhook handling (Recall may retry) and webhook signature verification.
- Structured logging, meaningful HTTP errors, and no hardcoded keys.
- After each phase: print a **Done checklist** and list what is still pending.
