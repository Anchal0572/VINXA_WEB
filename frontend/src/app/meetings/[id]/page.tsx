"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileDown, RefreshCw, Share2, Sparkles } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { AnalyticsTab } from "@/components/meeting/analytics-tab";
import { EmailsTab } from "@/components/meeting/emails-tab";
import { TranscriptTab } from "@/components/meeting/transcript-tab";
import {
  formatMs,
  PlatformPill,
  StatusBadge,
} from "@/components/meeting-helpers";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  API_BASE_URL,
  USE_MOCK,
  api,
  getCsrfTokenFromCookie,
  type LiveAskResponse,
  type LiveCatchupResponse,
} from "@/lib/api/client";

type TabId =
  "transcript" | "summary" | "actions" | "analytics" | "emails" | "chat";

export default function MeetingDetailPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const meetingId = params.id;
  const queryClient = useQueryClient();
  const { toast } = useToast();

  const [activeTab, setActiveTab] = useState<TabId>("transcript");
  const initialT = Number(searchParams.get("t") || "0");
  const [currentTimeMs, setCurrentTimeMs] = useState(
    Number.isFinite(initialT) ? initialT : 0
  );
  const mediaRef = useRef<HTMLVideoElement | HTMLAudioElement | null>(null);

  // Scoped Meeting Chat state
  const [chatQuestion, setChatQuestion] = useState("");
  const [chatMessages, setChatMessages] = useState<
    Array<{ role: string; content: string }>
  >([]);
  const [chatLoading, setChatLoading] = useState(false);

  // Live Assistance state (Catch me up & Live Ask)
  const [catchupData, setCatchupData] = useState<LiveCatchupResponse | null>(
    null
  );
  const [catchupLoading, setCatchupLoading] = useState(false);
  const [liveQuestion, setLiveQuestion] = useState("");
  const [liveAskData, setLiveAskData] = useState<LiveAskResponse | null>(null);
  const [liveAskLoading, setLiveAskLoading] = useState(false);
  const [nowTick, setNowTick] = useState(() => Date.now());

  useEffect(() => {
    if (!catchupData && !liveAskData) return;
    const timer = setInterval(() => setNowTick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [catchupData, liveAskData]);

  async function handleCatchup() {
    setCatchupLoading(true);
    try {
      const res = await api.catchupMeeting(meetingId);
      setCatchupData(res);
      setNowTick(Date.now());
      setActiveTab("transcript");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Catch-up failed", "error");
    } finally {
      setCatchupLoading(false);
    }
  }

  async function handleLiveAsk(e: React.FormEvent) {
    e.preventDefault();
    const q = liveQuestion.trim();
    if (!q) return;
    setLiveAskLoading(true);
    try {
      const res = await api.liveAskMeeting(meetingId, q);
      setLiveAskData(res);
      setNowTick(Date.now());
      setLiveQuestion("");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Live ask failed", "error");
    } finally {
      setLiveAskLoading(false);
    }
  }

  const meetingQuery = useQuery({
    queryKey: ["meeting", meetingId],
    queryFn: () => api.getMeeting(meetingId),
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st &&
        ["scheduled", "joining", "in_call", "processing"].includes(st)
        ? 2500
        : false;
    },
  });

  const transcriptQuery = useQuery({
    queryKey: ["meeting-transcript", meetingId],
    queryFn: () => api.getTranscript(meetingId, "segments", true),
    refetchInterval: () => {
      const st = meetingQuery.data?.status;
      return st && ["joining", "in_call", "processing"].includes(st)
        ? 3000
        : false;
    },
  });

  const summaryQuery = useQuery({
    queryKey: ["meeting-summary", meetingId],
    queryFn: () => api.getSummary(meetingId),
    refetchInterval: (q) =>
      !q.state.data &&
      ["joining", "in_call", "processing", "completed"].includes(
        meetingQuery.data?.status || ""
      )
        ? 2000
        : false,
  });

  useEffect(() => {
    if (meetingQuery.data?.status === "completed") {
      queryClient.invalidateQueries({
        queryKey: ["meeting-transcript", meetingId],
      });
      queryClient.invalidateQueries({
        queryKey: ["meeting-summary", meetingId],
      });
      queryClient.invalidateQueries({ queryKey: ["meeting-stats", meetingId] });
      queryClient.invalidateQueries({
        queryKey: ["meeting-action-items", meetingId],
      });
      queryClient.invalidateQueries({
        queryKey: ["meeting-emails", meetingId],
      });
    }
  }, [meetingQuery.data?.status, meetingId, queryClient]);

  const statsQuery = useQuery({
    queryKey: ["meeting-stats", meetingId],
    queryFn: () => api.getStats(meetingId),
  });

  const actionItemsQuery = useQuery({
    queryKey: ["meeting-action-items", meetingId],
    queryFn: () => api.listActionItems({ meeting_id: meetingId }),
  });

  const briefQuery = useQuery({
    queryKey: ["meeting-brief", meetingId],
    queryFn: () => api.getMeetingBrief(meetingId),
  });

  const regenMutation = useMutation({
    mutationFn: () => api.regenerateSummary(meetingId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["meeting-summary", meetingId],
      });
      queryClient.invalidateQueries({
        queryKey: ["meeting-action-items", meetingId],
      });
      toast("Summary regenerated");
    },
  });

  const toggleActionMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "open" | "done" }) =>
      api.updateActionItem(id, { status }),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["meeting-action-items", meetingId],
      });
    },
  });

  function handleSeekMs(ms: number) {
    setCurrentTimeMs(ms);
    if (mediaRef.current) {
      mediaRef.current.currentTime = ms / 1000;
      mediaRef.current.play().catch(() => {});
    }
    setActiveTab("transcript");
  }

  async function handleMeetingChat(e: React.FormEvent) {
    e.preventDefault();
    if (!chatQuestion.trim()) return;
    const q = chatQuestion.trim();
    setChatQuestion("");
    setChatMessages((prev) => [...prev, { role: "user", content: q }]);
    setChatLoading(true);
    try {
      if (USE_MOCK) {
        setChatMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: `Priya Nair stated: "We decided on $29 per seat for the starter tier." [${
              meetingQuery.data?.title || "Meeting"
            } - Priya Nair - 00:08]`,
          },
        ]);
        return;
      }
      const sess = await api.createChatSession({
        title: `Meeting: ${meetingQuery.data?.title || meetingId}`,
        scope: "meeting",
        meeting_ids: [meetingId],
      });
      const csrfToken = getCsrfTokenFromCookie();
      const resp = await fetch(
        `${API_BASE_URL}/api/chat/sessions/${sess.id}/messages`,
        {
          method: "POST",
          credentials: "include",
          headers: {
            "Content-Type": "application/json",
            ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
          },
          body: JSON.stringify({ content: q }),
        }
      );
      if (!resp.ok) {
        throw new Error(`Chat request failed (${resp.status})`);
      }
      const text = await resp.text();
      const doneLine = text
        .split("\n")
        .find((ln) => ln.startsWith('data: {"message_id"'));
      const answer = doneLine
        ? JSON.parse(doneLine.slice(6)).answer
        : "Answer received.";
      setChatMessages((prev) => [
        ...prev,
        { role: "assistant", content: answer },
      ]);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Chat failed", "error");
    } finally {
      setChatLoading(false);
    }
  }

  const meeting = meetingQuery.data;
  const summary = summaryQuery.data || null;
  const detailed = (summary?.detailed || {}) as {
    key_points?: Array<{
      text: string;
      speaker_name: string;
      timestamp_ms: number;
    }>;
    open_questions?: string[];
    unanswered_questions?: Array<{
      asker: string;
      timestamp_ms: number;
      quote: string;
    }>;
    risks_or_blockers?: string[];
  };
  const decisions = (summary?.decisions || []) as Array<{
    text: string;
    decided_by: string;
    timestamp_ms: number;
  }>;

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-6">
        {meetingQuery.isLoading ? (
          <Skeleton className="h-20 w-full" />
        ) : meeting ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-1">
              <h1 className="text-2xl font-bold tracking-tight">
                {meeting.title}
              </h1>
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <PlatformPill platform={meeting.platform} />
                <StatusBadge status={meeting.status} />
                {typeof meeting.health?.health_score === "number" && (
                  <Badge variant="outline">
                    Health {Math.round(meeting.health.health_score)}/100
                  </Badge>
                )}
                <Badge variant="outline">
                  Lang: {meeting.language || "auto"}
                </Badge>
                <label className="inline-flex items-center gap-1 cursor-pointer rounded border px-2 py-0.5">
                  <input
                    type="checkbox"
                    checked={Boolean(meeting.pii_redaction_enabled)}
                    onChange={async (e) => {
                      await api.updateMeetingSettings(meeting.id, {
                        pii_redaction_enabled: e.target.checked,
                      });
                      queryClient.invalidateQueries({
                        queryKey: ["meeting", meetingId],
                      });
                      toast(
                        e.target.checked
                          ? "PII redaction enabled for this meeting"
                          : "PII redaction disabled for this meeting"
                      );
                    }}
                  />
                  <span>PII Redact</span>
                </label>
                <span>{new Date(meeting.created_at).toLocaleString()}</span>
              </div>
            </div>
            {["joining", "in_call"].includes(meeting.status) && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => api.leaveMeeting(meeting.id)}
              >
                Leave Call
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              onClick={async () => {
                try {
                  const res = await api.createMeetingShare(meeting.id);
                  const url = `${window.location.origin}/share/${res.share_token}`;
                  await navigator.clipboard?.writeText(url);
                  toast(
                    `Read-only share link copied: /share/${res.share_token}`
                  );
                } catch (err) {
                  toast(
                    err instanceof Error ? err.message : "Share failed",
                    "error"
                  );
                }
              }}
            >
              <Share2 className="mr-1.5 h-3.5 w-3.5" />
              Share Notes
            </Button>
            <a
              href={`${API_BASE_URL}/api/meetings/${meeting.id}/pdf`}
              target="_blank"
              rel="noreferrer"
            >
              <Button variant="outline" size="sm">
                <FileDown className="mr-1.5 h-3.5 w-3.5" />
                PDF
              </Button>
            </a>
          </div>
        ) : null}

        {/* Pending from Before (Pre-Meeting Brief) */}
        {briefQuery.data && briefQuery.data.commitments.length > 0 && (
          <Card className="border-amber-500/40 bg-amber-500/5">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold">
                Pending from Before ({briefQuery.data.commitments.length})
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              {briefQuery.data.commitments.map((c) => (
                <div
                  key={c.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded border bg-background p-2.5"
                >
                  <div>
                    <div className="font-medium">
                      {c.owner_name}: {c.text}
                    </div>
                    <div className="text-xs italic text-muted-foreground">
                      &ldquo;{c.quote}&rdquo; ·{" "}
                      <Link
                        href={`/meetings/${c.source_meeting_id}?t=${c.promised_at_ms}`}
                        className="underline"
                      >
                        {c.source_meeting_title} ({formatMs(c.promised_at_ms)})
                      </Link>
                    </div>
                  </div>
                  <Badge
                    variant={
                      c.status === "overdue" ? "destructive" : "secondary"
                    }
                  >
                    {c.status}
                  </Badge>
                </div>
              ))}
            </CardContent>
          </Card>
        )}

        {/* Synced Audio/Video Player */}
        {(meeting?.video_url || meeting?.audio_url) && (
          <Card>
            <CardContent className="p-3">
              {meeting.video_url ? (
                <video
                  ref={mediaRef as React.RefObject<HTMLVideoElement>}
                  src={meeting.video_url}
                  controls
                  className="max-h-64 w-full rounded"
                  onTimeUpdate={(e) =>
                    setCurrentTimeMs(e.currentTarget.currentTime * 1000)
                  }
                />
              ) : (
                <audio
                  ref={mediaRef as React.RefObject<HTMLAudioElement>}
                  src={meeting.audio_url || undefined}
                  controls
                  className="w-full"
                  onTimeUpdate={(e) =>
                    setCurrentTimeMs(e.currentTarget.currentTime * 1000)
                  }
                />
              )}
            </CardContent>
          </Card>
        )}

        {/* Tabs */}
        <div className="flex flex-wrap gap-2 border-b pb-2" role="tablist">
          {(
            [
              ["transcript", "Transcript"],
              ["summary", "Summary"],
              ["actions", "Action Items"],
              ["analytics", "Analytics"],
              ["emails", "Emails"],
              ["chat", "Chat"],
            ] as const
          ).map(([id, label]) => (
            <Button
              key={id}
              role="tab"
              aria-selected={activeTab === id}
              variant={activeTab === id ? "default" : "outline"}
              size="sm"
              onClick={() => setActiveTab(id)}
            >
              {label}
            </Button>
          ))}
        </div>

        {activeTab === "transcript" && (
          <div className="grid gap-4 lg:grid-cols-3">
            <div className="lg:col-span-2">
              <TranscriptTab
                meetingId={meetingId}
                meetingStatus={meeting?.status || "completed"}
                initialItems={transcriptQuery.data?.items || []}
                currentTimeMs={currentTimeMs}
                onSeekMs={handleSeekMs}
              />
            </div>

            {/* Live Assistant Panel beside live transcript */}
            <div className="space-y-4">
              <Card>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="flex items-center gap-1.5 text-sm font-semibold">
                      <Sparkles className="h-4 w-4 text-primary" />
                      Live Assistant
                    </CardTitle>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void handleCatchup()}
                      disabled={catchupLoading}
                    >
                      {catchupLoading ? "Summarizing..." : "Catch me up"}
                    </Button>
                  </div>
                  {(catchupData || liveAskData) && (
                    <p className="text-[11px] text-muted-foreground">
                      Last updated{" "}
                      {Math.max(
                        0,
                        Math.floor(
                          (nowTick -
                            new Date(
                              (catchupData || liveAskData)!.generated_at
                            ).getTime()) /
                            1000
                        )
                      )}{" "}
                      seconds ago
                    </p>
                  )}
                </CardHeader>
                <CardContent className="space-y-4 text-sm">
                  {catchupLoading && (
                    <p className="animate-pulse text-xs text-muted-foreground">
                      Generating incremental catch-up...
                    </p>
                  )}
                  {catchupData && (
                    <div className="space-y-2 rounded-md border bg-muted/30 p-3 text-xs">
                      <div className="font-semibold">
                        Topic: {catchupData.current_topic}
                      </div>
                      <ul className="list-disc space-y-1 pl-4">
                        {catchupData.bullets.map((b, i) => (
                          <li key={i}>{b}</li>
                        ))}
                      </ul>
                      {catchupData.decisions_so_far.length > 0 && (
                        <div>
                          <span className="font-semibold">Decisions: </span>
                          {catchupData.decisions_so_far.join("; ")}
                        </div>
                      )}
                      {catchupData.open_questions.length > 0 && (
                        <div>
                          <span className="font-semibold">
                            Open questions:{" "}
                          </span>
                          {catchupData.open_questions.join("; ")}
                        </div>
                      )}
                      {catchupData.mentions_of_user.length > 0 && (
                        <div>
                          <span className="font-semibold">About you: </span>
                          {catchupData.mentions_of_user.join("; ")}
                        </div>
                      )}
                    </div>
                  )}

                  <form onSubmit={handleLiveAsk} className="space-y-2">
                    <div className="flex gap-2">
                      <Input
                        aria-label="Ask Vinxa live"
                        placeholder="Ask about this meeting so far..."
                        value={liveQuestion}
                        onChange={(e) => setLiveQuestion(e.target.value)}
                      />
                      <Button type="submit" size="sm" disabled={liveAskLoading}>
                        {liveAskLoading ? "..." : "Ask"}
                      </Button>
                    </div>
                  </form>

                  {liveAskLoading && (
                    <p className="animate-pulse text-xs text-muted-foreground">
                      Vinxa is searching this meeting...
                    </p>
                  )}
                  {liveAskData && (
                    <div className="space-y-2 rounded-md border p-3 text-xs">
                      <p className="leading-relaxed">{liveAskData.answer}</p>
                      {liveAskData.citations.length > 0 && (
                        <div className="space-y-1 border-t pt-2">
                          <div className="font-semibold text-muted-foreground">
                            Citations
                          </div>
                          {liveAskData.citations.map((c, idx) => (
                            <button
                              key={idx}
                              type="button"
                              onClick={() => handleSeekMs(c.start_ms)}
                              className="block text-left text-[11px] text-primary hover:underline"
                            >
                              [{c.speaker} · {formatMs(c.start_ms)}] &ldquo;
                              {c.quote}&rdquo;
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        )}

        {activeTab === "summary" && (
          <div className="space-y-4">
            <div className="flex justify-end">
              <Button
                variant="outline"
                size="sm"
                onClick={() => regenMutation.mutate()}
                disabled={regenMutation.isPending}
              >
                <RefreshCw className="mr-1.5 h-4 w-4" />
                Regenerate Summary
              </Button>
            </div>
            {!summary ? (
              <Card>
                <CardContent className="py-8 text-center text-sm text-muted-foreground">
                  Summary is not ready yet. It generates automatically when the
                  meeting ends.
                </CardContent>
              </Card>
            ) : (
              <div className="grid gap-4 md:grid-cols-2">
                <Card className="md:col-span-2">
                  <CardHeader>
                    <CardTitle>TL;DR</CardTitle>
                  </CardHeader>
                  <CardContent className="text-sm leading-relaxed">
                    {summary.tldr}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Key Points</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2">
                    {(detailed.key_points || []).map((kp, i) => (
                      <div
                        key={i}
                        className="flex items-start justify-between gap-2 text-sm"
                      >
                        <span>
                          <strong>{kp.speaker_name}:</strong> {kp.text}
                        </span>
                        <button
                          type="button"
                          onClick={() => handleSeekMs(kp.timestamp_ms)}
                          className="shrink-0 rounded bg-secondary px-2 py-0.5 text-xs hover:bg-primary hover:text-primary-foreground"
                        >
                          {formatMs(kp.timestamp_ms)}
                        </button>
                      </div>
                    ))}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Decisions</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2">
                    {decisions.map((d, i) => (
                      <div
                        key={i}
                        className="flex items-start justify-between gap-2 text-sm"
                      >
                        <span>
                          {d.text}{" "}
                          <span className="text-xs text-muted-foreground">
                            ({d.decided_by})
                          </span>
                        </span>
                        <button
                          type="button"
                          onClick={() => handleSeekMs(d.timestamp_ms)}
                          className="shrink-0 rounded bg-secondary px-2 py-0.5 text-xs hover:bg-primary hover:text-primary-foreground"
                        >
                          {formatMs(d.timestamp_ms)}
                        </button>
                      </div>
                    ))}
                  </CardContent>
                </Card>

                {/* Unanswered Questions */}
                <Card>
                  <CardHeader>
                    <CardTitle>Unanswered Questions</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    {(detailed.unanswered_questions || []).length === 0 ? (
                      <p className="text-muted-foreground">
                        All questions raised in this meeting were addressed.
                      </p>
                    ) : (
                      (detailed.unanswered_questions || []).map((uq, i) => (
                        <div
                          key={i}
                          className="flex items-start justify-between gap-2"
                        >
                          <span>
                            <strong>{uq.asker}:</strong> &ldquo;{uq.quote}
                            &rdquo;
                          </span>
                          <button
                            type="button"
                            onClick={() => handleSeekMs(uq.timestamp_ms)}
                            className="shrink-0 rounded bg-secondary px-2 py-0.5 text-xs hover:bg-primary hover:text-primary-foreground"
                          >
                            {formatMs(uq.timestamp_ms)}
                          </button>
                        </div>
                      ))
                    )}
                  </CardContent>
                </Card>

                {/* Meeting Health Breakdown */}
                <Card>
                  <CardHeader>
                    <CardTitle>
                      Meeting Health{" "}
                      {typeof meeting?.health?.health_score === "number"
                        ? `(${Math.round(meeting.health.health_score)}/100)`
                        : ""}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    {meeting?.health?.breakdown ? (
                      <>
                        <div className="grid grid-cols-2 gap-2 text-xs">
                          {Object.entries(meeting.health.breakdown).map(
                            ([k, v]) => (
                              <div
                                key={k}
                                className="flex items-center justify-between rounded border px-2 py-1"
                              >
                                <span className="capitalize">
                                  {k.replace(/_/g, " ")}
                                </span>
                                <span className="font-semibold">{v}</span>
                              </div>
                            )
                          )}
                        </div>
                        {(meeting.health.tips || []).length > 0 && (
                          <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                            {(meeting.health.tips || []).map((tip, idx) => (
                              <li key={idx}>{tip}</li>
                            ))}
                          </ul>
                        )}
                      </>
                    ) : (
                      <p className="text-muted-foreground">
                        Health breakdown will appear once processing completes.
                      </p>
                    )}
                  </CardContent>
                </Card>
              </div>
            )}
          </div>
        )}

        {activeTab === "actions" && (
          <Card>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b bg-muted/50 text-left">
                  <tr>
                    <th className="p-3">Done</th>
                    <th className="p-3">Task</th>
                    <th className="p-3">Owner</th>
                    <th className="p-3">Priority</th>
                    <th className="p-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {(actionItemsQuery.data || []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={5}
                        className="p-6 text-center text-muted-foreground"
                      >
                        No action items extracted yet.
                      </td>
                    </tr>
                  ) : (
                    (actionItemsQuery.data || []).map((ai) => (
                      <tr key={ai.id}>
                        <td className="p-3">
                          <input
                            type="checkbox"
                            aria-label={`Mark ${ai.description} done`}
                            checked={ai.status === "done"}
                            onChange={(e) =>
                              toggleActionMutation.mutate({
                                id: ai.id,
                                status: e.target.checked ? "done" : "open",
                              })
                            }
                          />
                        </td>
                        <td className="p-3">{ai.description}</td>
                        <td className="p-3">{ai.owner_name}</td>
                        <td className="p-3 capitalize">{ai.priority}</td>
                        <td className="p-3">
                          <Badge
                            variant={
                              ai.status === "done" ? "success" : "secondary"
                            }
                          >
                            {ai.status}
                          </Badge>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </CardContent>
          </Card>
        )}

        {activeTab === "analytics" && (
          <AnalyticsTab
            stats={statsQuery.data?.stats}
            segments={transcriptQuery.data?.items || []}
            summary={summary}
          />
        )}

        {activeTab === "emails" && <EmailsTab meetingId={meetingId} />}

        {activeTab === "chat" && (
          <Card>
            <CardHeader>
              <CardTitle>Ask Vinxa about this meeting</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="max-h-72 space-y-3 overflow-y-auto">
                {chatMessages.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    Ask any question about decisions, speakers, or action items
                    in this meeting.
                  </p>
                ) : (
                  chatMessages.map((m, i) => (
                    <div
                      key={i}
                      className={`rounded-lg p-3 text-sm ${
                        m.role === "user"
                          ? "ml-auto max-w-lg bg-primary text-primary-foreground"
                          : "bg-muted"
                      }`}
                    >
                      {m.content}
                    </div>
                  ))
                )}
              </div>
              <form onSubmit={handleMeetingChat} className="flex gap-2">
                <Input
                  placeholder="Ask a question about this meeting..."
                  value={chatQuestion}
                  onChange={(e) => setChatQuestion(e.target.value)}
                />
                <Button type="submit" disabled={chatLoading}>
                  {chatLoading ? "Thinking..." : "Ask"}
                </Button>
              </form>
            </CardContent>
          </Card>
        )}
      </div>

      {/* Floating Catch me up button */}
      <Button
        onClick={() => void handleCatchup()}
        disabled={catchupLoading}
        className="fixed bottom-6 right-6 z-40 shadow-lg"
      >
        <Sparkles className="mr-1.5 h-4 w-4" />
        {catchupLoading ? "Catching up..." : "Catch me up"}
      </Button>
    </AppShell>
  );
}
