# VINXA Web — One-Page PRD, Architecture & Privacy Note

---

## 1. One-Page PRD (Product Requirements Document)

### User & Job-to-Be-Done
- **Primary User:** Team leads, engineers, and product managers on back-to-back calls (English & Hinglish teams).
- **Job-to-Be-Done:** *"As a team lead on back-to-back calls, I want to open a browser tab (or paste a meeting link), hit record, and get accurate, shareable notes, commitments, and a PDF recap in my inbox the moment the call ends."*

### Problem Statement
- Manual note-taking breaks focus during live discussions.
- Single-stream transcribers misattribute overlapping speech and fail on code-switched Hinglish.
- Generic AI summaries lack speaker/timestamp proof, miss cross-meeting commitments, and force users to manually copy notes into email or Jira/Azure DevOps.

### Must-Have Scope (Shipped)
1. **Zero-Install Browser Capture:** Record from Microphone, Shared Browser Tab (`getDisplayMedia`), or Mic + Tab mix (`AudioContext`) over WebSocket (`<2s` lag) on Chrome and Edge.
2. **Meeting Bot Fallback:** Dispatch a Recall.ai bot to Google Meet, Zoom, or Teams URLs (plus one-click **Replay demo meeting** for offline resilience).
3. **Speaker-Attributed Live Transcript:** Real-time streaming with speaker labels, `mm:ss` timestamps, and hybrid overlapping-speech resolution.
4. **Instant Post-Call Notes:** Structured TL;DR summary, decisions, action items, unanswered questions, and 0–100 Meeting Health Score.
5. **Shareable Read-Only Notes:** One-click `/share/[token]` public link (with optional password protection) + multi-page PDF export (`GET /api/meetings/{id}/pdf`).

### Stretch Goals (Shipped)
- **Live Moment Highlights:** Bookmark key moments during/after a call and jump straight to the timestamp.
- **Ask Past Meetings (`/chat`):** Cross-meeting hybrid RAG (`pgvector` + `tsvector` + RRF) with clickable `[meeting · speaker · mm:ss]` citations and chronological timelines.
- **Multilingual / Hinglish:** `auto | en | hi | hinglish` support preserving names, numbers, and technical terms.
- **Jira & Azure DevOps Webhooks:** Export action items directly via `POST /api/action-items/webhook`.
- **Auto-PDF Email Delivery:** Automatically emails the summary + full transcript PDF to the user's registered email when a browser recording or live meeting finishes.

### Non-Goals (Explicitly Out of Scope)
- Native desktop/mobile OS installers (browser-first web app).
- Video screen-recording storage/editing (VINXA focuses on audio, transcripts, and structured memory).
- Autonomous bots that speak or interrupt participants in live calls.

### Success Measures (Measured on `/benchmark`)
- **Transcription & Diarization:** `100.0%` segment/word accuracy and `0.0%` DER on overlapping-speech eval fixtures (`vinxa_hybrid`).
- **RAG Grounding:** `100.0%` citation accuracy, `100.0%` answer faithfulness, `100.0%` not-found correctness across 32 eval questions.
- **Speed:** `38.14 ms` p50 retrieval latency (`60.64 ms` p95); `<2s` live transcription streaming lag.

---

## 2. System Architecture Diagram

```mermaid
flowchart LR
    U["Browser (Chrome / Edge)<br/>Mic + getDisplayMedia Tab Audio"] -->|WebM/Opus WS<br/>/ws/meetings/:id/audio| API["FastAPI Backend"]
    R["Google Meet / Zoom / Teams<br/>(Recall.ai Bot)"] -->|Signed Webhooks<br/>/api/webhooks/recall| API

    API -->|Live Audio Stream| DG["Deepgram Nova-2 STT<br/>(Multi-lang / Diarize)"]
    DG -->|Interim & Final Transcripts| API

    API -->|Enqueue Post-Call Jobs| RD["Redis + Arq Worker"]
    API -->|Live Segments SSE| UI["Next.js 14 Frontend<br/>(/dashboard, /meetings, /chat)"]

    RD -->|PII Redaction + LLM| LLM["Gemini / Fallback Synthesis"]
    LLM -->|Summary, Health, Commitments| PG["PostgreSQL 16 + pgvector<br/>(Transcripts, Chunks, FTS)"]
    API -->|Hybrid Vector + FTS RRF| PG

    RD -->|Auto-PDF Recap| EM["Resend Mailer + PDF Export"]
    API -->|Read-Only Link| SH["/share/[token] Public View"]
    API -->|Action Items Export| WH["Jira / Azure DevOps Webhook"]
```

### Where Data Is Stored
- **PostgreSQL 16 + `pgvector`**: Users, meetings, participants, timestamped transcript segments, summaries, `health` JSONB, action items, commitments, email logs, share tokens, soundbites, and `768`-dim vector embeddings + `tsvector` FTS indexes.
- **Redis**: Arq background job queue, live rate limiting, and short-lived catch-up/LLM response caches.

---

## 3. Privacy & Consent Note

1. **Visible Recording Indicators:**
   - **Browser Capture:** Displays a live pulsing **`REC · mm:ss`** badge while microphone/tab capture is active, and stops all `MediaStream` tracks immediately when **Stop** is clicked.
   - **Meeting Bot:** Automatically posts a consent notice in the meeting chat upon joining (*"Vinxa is recording this meeting for notes..."*).
2. **PII Redaction Before AI Processing:**
   - Users can enable **PII Redaction** globally (`/settings`) or per meeting to mask phone numbers, emails, card numbers, and Aadhaar/PAN-style IDs (`[PHONE]`, `[EMAIL]`, etc.) before text is sent to LLMs or embedded into `pgvector`.
3. **Full Data Deletion:**
   - `DELETE /api/meetings/{id}` permanently deletes a meeting and cascades deletion across transcripts, summaries, vector chunks, action items, commitments, and email logs.
4. **Controlled Sharing:**
   - `/share/[token]` links are read-only and support optional password protection.
