# VINXA — AI Meeting Intelligence Platform

VINXA is an AI meeting-notes and memory platform for teams. It dispatches a meeting bot (via Recall.ai) to Google Meet, Zoom, and Microsoft Teams calls, handles overlapping speech with hybrid speaker diarization, streams live transcripts, extracts commitments and unanswered questions, answers cross-meeting questions with `[meeting · speaker · mm:ss]` citations, and emails personalised PDF recaps automatically when a meeting ends.

---

## Key Features

- **Browser Mic & Shared Tab Recording (No Bot Needed)**: Record directly from microphone, shared browser tab (`getDisplayMedia`), or both (`AudioContext` mix) via WebSocket (`WS /ws/meetings/{id}/audio`) to Deepgram with `<2s` lag on Chrome and Edge.
- **Live Bot Dispatch & Replay Demo**: Send VINXA to any Google Meet / Zoom / Teams URL, or click **Replay demo meeting** (`POST /api/meetings/replay-demo`) to stream a heavy-overlap meeting through the real webhook → Arq worker → SSE pipeline.
- **Shareable Read-Only Notes (`/share/[token]`) & Live Highlights**: One-click **Share Notes** link (with optional password), plus live `Bookmark` moment highlighting with instant timestamp jump.
- **Jira / Azure DevOps Webhook Export**: Export open or selected action items directly to Jira, Azure DevOps, or custom webhooks (`POST /api/action-items/webhook`).
- **Hybrid Speaker Diarization & Overlap Attribution**: Resolves speaker turns across participant audio streams and active-speaker events (`100%` segment/word accuracy in eval harness).
- **Live Assistance (`Catch me up` & `Live Ask`)**: Get an instant mid-meeting summary or ask questions about the ongoing call with speaker-attributed citations.
- **Cross-Meeting Cited RAG (`/chat`)**: Hybrid vector (`pgvector`) + full-text (`tsvector`) + RRF fusion & chronological timeline queries (`"How did our pricing decision change over time?"`) with strict grounding.
- **Commitment Tracker (`/commitments`)**: Tracks promises made across meetings (`open` → `done` / `overdue`) and flags decision contradictions.
- **Hinglish / Multilingual Support**: Supports `auto | en | hi | hinglish` STT/output preferences while preserving names, numbers, and technical terms.
- **Meeting Health Score & Unanswered Questions**: Scores meetings `0–100` across talk-time balance, overlap ratio, decisions, action items, and unanswered questions.
- **PII Redaction Toggle**: Masks phone numbers, emails, card numbers, and Aadhaar/PAN-style IDs before LLM and embedding calls.
- **Auto-PDF Summary + Transcript Emails**: Generates personalised follow-up emails and attaches a multi-page PDF report (`GET /api/meetings/{id}/pdf`) automatically via Resend when a live meeting finishes.
- **Real Benchmark Page (`/benchmark`)**: Displays measured evaluation results (`eval/reports/latest.json`) for diarization, retrieval Recall@5 / MRR, and latency.

---

## Monorepo Structure

```text
vinxa_Web/
├── backend/          # FastAPI + SQLAlchemy 2 + Alembic + Arq worker
├── frontend/         # Next.js 14 App Router + TypeScript + Tailwind + shadcn/ui
├── infra/            # docker-compose.yml (postgres+pgvector, redis, backend, worker, frontend)
├── sample_data/      # Mock transcripts & sample webhook payloads
├── docs/             # DEMO.md, FEATURES.md, RECALL_SETUP.md
├── .env.example      # Environment variable template
└── Makefile          # Convenience commands (up, seed-demo, test, lint)
```

---

## Quick Start (Fresh Clone)

1. **Configure environment**
   ```bash
   cp .env.example .env
   ```
   *(Keep `MOCK_MODE=true` for offline/demo mode, or set `MOCK_MODE=false` with `RECALL_API_KEY`, `DEEPGRAM_API_KEY`, `GEMINI_API_KEY`, `RESEND_API_KEY`, and `PUBLIC_BASE_URL` for live meetings.)*

2. **Start all services**
   ```bash
   make up
   ```
   *(Runs `docker compose -f infra/docker-compose.yml up -d --build`.)*

3. **Seed 6 realistic demo meetings**
   ```bash
   make seed-demo
   ```
   Demo login: `demo@vinxa.ai` / `DemoPass123!`

4. **Open the app**
   - Frontend: `http://localhost:3000`
   - Backend API / Health: `http://localhost:8000/health`

---

## Verification & Evaluation Commands

```bash
# Backend type-check & test suite (57 tests)
docker compose -f infra/docker-compose.yml exec -T backend mypy app
docker compose -f infra/docker-compose.yml exec -T backend pytest -v

# Refresh real benchmark metrics
docker compose -f infra/docker-compose.yml exec -T backend python -m eval.run --all

# Frontend lint & type-check
cd frontend && npm run lint && npx tsc --noEmit
```

For a 5-minute guided walkthrough, see [docs/DEMO.md](docs/DEMO.md) and [docs/FEATURES.md](docs/FEATURES.md).
