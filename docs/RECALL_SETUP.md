# Recall.ai Setup Guide (Local & Live Testing)

## 1. Choose Your Recall Region Base URL
Set `RECALL_BASE_URL` in `.env` to match your Recall.ai workspace region:
- US West: `https://us-west-2.recall.ai/api/v1` (default)
- US East: `https://us-east-1.recall.ai/api/v1`
- EU Central: `https://eu-central-1.recall.ai/api/v1`
- AP Northeast: `https://ap-northeast-1.recall.ai/api/v1`

## 2. Expose Localhost with ngrok
Recall.ai webhooks and real-time transcript streams require a publicly reachable HTTPS URL.

1. Start VINXA:
   ```bash
   docker compose -f infra/docker-compose.yml up --build -d
   ```
2. Start ngrok pointing to the backend port (`8000`):
   ```bash
   ngrok http 8000
   ```
3. Copy the HTTPS forwarding URL (e.g. `https://abcd-1234.ngrok-free.app`) and set in `.env`:
   ```env
   PUBLIC_BASE_URL=https://abcd-1234.ngrok-free.app
   MOCK_MODE=false
   RECALL_API_KEY=your_recall_api_key
   ```

## 3. Register Webhook Endpoint & Signing Secret
1. Open the **Recall.ai Dashboard → Webhooks**.
2. Add endpoint URL:
   ```text
   https://<your-ngrok-domain>/api/webhooks/recall
   ```
3. Subscribe to bot & transcript events:
   - `bot.joining_call`
   - `bot.in_waiting_room`
   - `bot.in_call_not_recording`
   - `bot.in_call_recording`
   - `bot.call_ended`
   - `bot.done`
   - `bot.fatal`
   - `transcript.done`
   *(Real-time `transcript.data`, `transcript.partial_data`, and `participant_events.*` are automatically configured per bot via `recording_config.realtime_endpoints`.)*
4. Copy the webhook signing secret (`whsec_...`) and set it in `.env`:
   ```env
   RECALL_WEBHOOK_SECRET=whsec_...
   ```
5. Restart `backend` and `worker` so they pick up the updated `.env`:
   ```bash
   docker compose -f infra/docker-compose.yml restart backend worker
   ```

## 4. Test with a Live Google Meet / Zoom / Teams Call
1. Call `POST /api/meetings`:
   ```bash
   curl -X POST http://localhost:8000/api/meetings \
     -H "Content-Type: application/json" \
     -d '{"meeting_url": "https://meet.google.com/xxx-yyyy-zzz", "title": "Live Test"}'
   ```
2. Admit **Vinxa Notetaker** from the meeting's waiting room.
3. Verify events are arriving in `webhook_events` and `GET /api/meetings/{id}` updates `status` (`joining` → `in_call` → `processing`).
