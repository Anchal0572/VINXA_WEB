import type { components } from "./schema";

export type MeetingRead = components["schemas"]["MeetingRead"];
export type TranscriptPageResponse =
  components["schemas"]["TranscriptPageResponse"];
export type MeetingStatsResponse =
  components["schemas"]["MeetingStatsResponse"];
export type SummaryRead = components["schemas"]["SummaryRead"];
export type ActionItemRead = components["schemas"]["ActionItemRead"];
export type EmailLogRead = components["schemas"]["EmailLogRead"];
export type ChatSessionRead = components["schemas"]["ChatSessionRead"];
export type ChatSessionDetail = components["schemas"]["ChatSessionDetail"];
export type SearchResponse = components["schemas"]["SearchResponse"];
export type UserRead = components["schemas"]["UserRead"];

const MOCK_MEETING_ID = "11111111-1111-1111-1111-111111111111";

export const MOCK_USER: UserRead = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "anchal@vinxa.ai",
  name: "Anchal Keshri",
  created_at: "2026-11-30T09:00:00Z",
  updated_at: "2026-11-30T09:00:00Z",
};

export const MOCK_MEETINGS: MeetingRead[] = [
  {
    id: MOCK_MEETING_ID,
    owner_id: MOCK_USER.id,
    title: "Q4 Pricing & Diarization Architecture",
    platform: "meet",
    meeting_url: "https://meet.google.com/abc-defg-hij",
    recall_bot_id: "mock-bot-001",
    status: "completed",
    started_at: "2026-11-30T10:00:00Z",
    ended_at: "2026-11-30T10:32:00Z",
    duration_sec: 1920,
    language: "en",
    audio_url: null,
    video_url: null,
    created_at: "2026-11-30T10:00:00Z",
    updated_at: "2026-11-30T10:32:00Z",
  },
];

export const MOCK_TRANSCRIPT: TranscriptPageResponse = {
  meeting_id: MOCK_MEETING_ID,
  mode: "segments",
  total: 4,
  limit: 100,
  offset: 0,
  overlap_groups: [
    {
      id: "22222222-2222-2222-2222-222222222222",
      start_ms: 8000,
      end_ms: 12000,
      overlap_type: "interruption",
      participant_ids: [],
    },
  ] as unknown as TranscriptPageResponse["overlap_groups"],
  items: [
    {
      id: "seg-1",
      segment_ids: ["seg-1"],
      speaker_name: "Anchal Keshri",
      speaker_source: "participant_stream",
      speaker_confidence: 0.95,
      start_ms: 2000,
      end_ms: 7500,
      text: "Welcome everyone. Let us finalize the Q4 pricing and hybrid retrieval targets.",
      is_overlap: false,
      overlap_group_id: null,
      overlap_type: null,
      is_final: true,
    },
    {
      id: "seg-2",
      segment_ids: ["seg-2"],
      speaker_name: "Priya Nair",
      speaker_source: "participant_stream",
      speaker_confidence: 0.95,
      start_ms: 8000,
      end_ms: 11500,
      text: "We decided on $29 per seat for the starter tier with a 20% annual discount.",
      is_overlap: true,
      overlap_group_id: "22222222-2222-2222-2222-222222222222",
      overlap_type: "interruption",
      is_final: true,
    },
    {
      id: "seg-3",
      segment_ids: ["seg-3"],
      speaker_name: "Rohan Verma",
      speaker_source: "active_speaker",
      speaker_confidence: 0.64,
      start_ms: 9200,
      end_ms: 12000,
      text: "And pgvector HNSW keeps our retrieval latency under 200ms.",
      is_overlap: true,
      overlap_group_id: "22222222-2222-2222-2222-222222222222",
      overlap_type: "interruption",
      is_final: true,
    },
    {
      id: "seg-4",
      segment_ids: ["seg-4"],
      speaker_name: "Anchal Keshri",
      speaker_source: "participant_stream",
      speaker_confidence: 0.95,
      start_ms: 13000,
      end_ms: 18000,
      text: "Awesome, let's ship the demo by Friday.",
      is_overlap: false,
      overlap_group_id: null,
      overlap_type: null,
      is_final: true,
    },
  ],
};

export const MOCK_STATS = {
  meeting_id: MOCK_MEETING_ID,
  stats: {
    total_talk_time_sec: 16.8,
    turn_count: 4,
    segment_count: 4,
    overlap_summary: {
      total_groups: 1,
      interruptions: 1,
      backchannels: 0,
      crosstalk: 0,
    },
    longest_monologue: { speaker_name: "Anchal Keshri", duration_sec: 5.5 },
    speakers: [
      {
        speaker_name: "Anchal Keshri",
        talk_time_sec: 10.5,
        speaking_share_pct: 62.5,
        interruptions_initiated: 0,
      },
      {
        speaker_name: "Priya Nair",
        talk_time_sec: 3.5,
        speaking_share_pct: 20.8,
        interruptions_initiated: 0,
      },
      {
        speaker_name: "Rohan Verma",
        talk_time_sec: 2.8,
        speaking_share_pct: 16.7,
        interruptions_initiated: 1,
      },
    ],
  },
} as unknown as MeetingStatsResponse;

export const MOCK_SUMMARY = {
  id: "33333333-3333-3333-3333-333333333333",
  meeting_id: MOCK_MEETING_ID,
  tldr: "Team aligned on $29/seat starter pricing with 20% annual discount and sub-200ms pgvector HNSW retrieval.",
  detailed: {
    key_points: [
      {
        text: "Starter tier set at $29/seat.",
        speaker_name: "Priya Nair",
        timestamp_ms: 8000,
      },
      {
        text: "pgvector HNSW latency under 200ms.",
        speaker_name: "Rohan Verma",
        timestamp_ms: 9200,
      },
    ],
    open_questions: ["Should we enable auto-send emails by default?"],
    risks_or_blockers: [],
  },
  topics: [{ title: "Pricing & Retrieval", start_ms: 2000, end_ms: 18000 }],
  decisions: [
    {
      text: "Set starter tier to $29/seat.",
      decided_by: "Priya Nair",
      timestamp_ms: 8000,
    },
  ],
  sentiment: {
    overall: "positive",
    score: 0.81,
    by_speaker: [
      { speaker_name: "Anchal Keshri", sentiment: "positive", score: 0.85 },
      { speaker_name: "Priya Nair", sentiment: "positive", score: 0.8 },
      { speaker_name: "Rohan Verma", sentiment: "positive", score: 0.78 },
    ],
  },
  created_at: "2026-11-30T10:32:00Z",
  updated_at: "2026-11-30T10:32:00Z",
} as unknown as SummaryRead;

export const MOCK_ACTION_ITEMS: ActionItemRead[] = [
  {
    id: "44444444-4444-4444-4444-444444444444",
    meeting_id: MOCK_MEETING_ID,
    owner_participant_id: null,
    owner_name: "Rohan Verma",
    description: "Benchmark pgvector HNSW retrieval latency under 200ms",
    due_date: null,
    priority: "high",
    status: "open",
    source_segment_id: "seg-3",
    created_at: "2026-11-30T10:32:00Z",
    updated_at: "2026-11-30T10:32:00Z",
  },
];

export const MOCK_EMAILS: EmailLogRead[] = [
  {
    id: "55555555-5555-5555-5555-555555555555",
    meeting_id: MOCK_MEETING_ID,
    participant_id: null,
    to_email: "priya@vinxa.ai",
    subject:
      "Q4 Pricing & Diarization Architecture - your summary and action items",
    body_html:
      "<p>Hi Priya Nair, here is your personalised recap for Q4 Pricing &amp; Diarization Architecture.</p>",
    status: "draft",
    provider_message_id: null,
    sent_at: null,
    created_at: "2026-11-30T10:32:00Z",
    updated_at: "2026-11-30T10:32:00Z",
  },
];
