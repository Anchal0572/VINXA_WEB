"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, CheckSquare, Clock, Video } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { BrowserRecorder } from "@/components/browser-recorder";
import {
  detectPlatformFromUrl,
  PlatformPill,
  StatusBadge,
} from "@/components/meeting-helpers";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api/client";

export default function DashboardPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { toast } = useToast();

  const [meetingUrl, setMeetingUrl] = useState("");
  const [title, setTitle] = useState("");
  const [joinAt, setJoinAt] = useState("");
  const [language, setLanguage] = useState<"auto" | "en" | "hi" | "hinglish">(
    "auto"
  );
  const [piiRedaction, setPiiRedaction] = useState(false);

  const detectedPlatform = detectPlatformFromUrl(meetingUrl);

  const meetingsQuery = useQuery({
    queryKey: ["meetings"],
    queryFn: api.listMeetings,
    refetchInterval: (q) => {
      const list = q.state.data || [];
      return list.some((m) =>
        ["joining", "in_call", "processing"].includes(m.status)
      )
        ? 2500
        : false;
    },
  });

  const actionItemsQuery = useQuery({
    queryKey: ["action-items", "open"],
    queryFn: () => api.listActionItems({ status: "open" }),
  });

  const overdueCommitmentsQuery = useQuery({
    queryKey: ["commitments", "overdue"],
    queryFn: () => api.listCommitments({ status: "overdue" }),
  });

  const createMutation = useMutation({
    mutationFn: api.createMeeting,
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["meetings"] });
      toast("Vinxa bot dispatched to meeting");
      router.push(`/meetings/${created.id}`);
    },
    onError: (err) => {
      toast(err instanceof Error ? err.message : "Failed to send bot", "error");
    },
  });

  const replayMutation = useMutation({
    mutationFn: api.replayDemoMeeting,
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["meetings"] });
      toast("Replaying heavy-overlap demo meeting live");
      router.push(`/meetings/${created.id}`);
    },
    onError: (err) => {
      toast(err instanceof Error ? err.message : "Replay failed", "error");
    },
  });

  function handleDispatch(e: React.FormEvent) {
    e.preventDefault();
    if (!meetingUrl.trim()) return;
    createMutation.mutate({
      meeting_url: meetingUrl.trim(),
      title: title.trim() || undefined,
      join_at: joinAt ? new Date(joinAt).toISOString() : undefined,
      language,
      pii_redaction_enabled: piiRedaction ? true : null,
    });
  }

  const meetings = meetingsQuery.data || [];
  const totalHours = (
    meetings.reduce((acc, m) => acc + (m.duration_sec || 0), 0) / 3600
  ).toFixed(1);
  const openItemsCount = actionItemsQuery.data?.length ?? 0;
  const overdueCount = overdueCommitmentsQuery.data?.length ?? 0;

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Dashboard</h1>
          <p className="text-sm text-muted-foreground">
            Send Vinxa to any Google Meet, Zoom, or Microsoft Teams call.
          </p>
        </div>

        {/* Stats Cards */}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                Total Meetings
              </CardTitle>
              <Video className="h-4 w-4 text-muted-foreground" />
            </CardHeader>
            <CardContent>
              {meetingsQuery.isLoading ? (
                <Skeleton className="h-8 w-16" />
              ) : (
                <div className="text-2xl font-bold">{meetings.length}</div>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                Hours Recorded
              </CardTitle>
              <Clock className="h-4 w-4 text-muted-foreground" />
            </CardHeader>
            <CardContent>
              {meetingsQuery.isLoading ? (
                <Skeleton className="h-8 w-16" />
              ) : (
                <div className="text-2xl font-bold">{totalHours}h</div>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                Open Action Items
              </CardTitle>
              <CheckSquare className="h-4 w-4 text-muted-foreground" />
            </CardHeader>
            <CardContent>
              {actionItemsQuery.isLoading ? (
                <Skeleton className="h-8 w-16" />
              ) : (
                <div className="text-2xl font-bold">{openItemsCount}</div>
              )}
            </CardContent>
          </Card>
          <Link href="/commitments" className="block">
            <Card className="transition-colors hover:border-destructive/60">
              <CardHeader className="flex flex-row items-center justify-between pb-2">
                <CardTitle className="text-sm font-medium text-muted-foreground">
                  Overdue Commitments
                </CardTitle>
                <AlertTriangle className="h-4 w-4 text-destructive" />
              </CardHeader>
              <CardContent>
                {overdueCommitmentsQuery.isLoading ? (
                  <Skeleton className="h-8 w-16" />
                ) : (
                  <div className="text-2xl font-bold text-destructive">
                    {overdueCount}
                  </div>
                )}
              </CardContent>
            </Card>
          </Link>
        </div>

        {/* Browser Mic / Shared Tab Live Recorder */}
        <BrowserRecorder />

        {/* Send Vinxa Bot Box */}
        <Card className="border-primary/20">
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-lg">
                <Bot className="h-5 w-5 text-primary" />
                Send Vinxa bot to a meeting
              </CardTitle>
              <div className="flex items-center gap-2">
                {detectedPlatform && (
                  <PlatformPill platform={detectedPlatform} />
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => replayMutation.mutate()}
                  disabled={replayMutation.isPending}
                >
                  {replayMutation.isPending
                    ? "Starting replay..."
                    : "Replay demo meeting"}
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={handleDispatch}
              className="grid gap-3 md:grid-cols-12"
            >
              <div className="md:col-span-5">
                <Input
                  aria-label="Meeting link"
                  placeholder="Paste Meet, Zoom, or Teams link (e.g. https://meet.google.com/...)"
                  value={meetingUrl}
                  onChange={(e) => setMeetingUrl(e.target.value)}
                  required
                />
              </div>
              <div className="md:col-span-3">
                <Input
                  aria-label="Optional meeting title"
                  placeholder="Title (optional)"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="md:col-span-2">
                <Input
                  aria-label="Optional schedule time"
                  type="datetime-local"
                  value={joinAt}
                  onChange={(e) => setJoinAt(e.target.value)}
                />
              </div>
              <div className="md:col-span-2">
                <Button
                  type="submit"
                  className="w-full"
                  disabled={createMutation.isPending}
                >
                  {createMutation.isPending ? "Sending..." : "Send Bot"}
                </Button>
              </div>
              <div className="md:col-span-12 flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
                <label className="flex items-center gap-2">
                  <span>Language:</span>
                  <select
                    aria-label="Meeting language"
                    value={language}
                    onChange={(e) =>
                      setLanguage(
                        e.target.value as "auto" | "en" | "hi" | "hinglish"
                      )
                    }
                    className="h-7 rounded border bg-background px-2 text-xs text-foreground"
                  >
                    <option value="auto">Auto (Multi)</option>
                    <option value="en">English</option>
                    <option value="hi">Hindi</option>
                    <option value="hinglish">Hinglish</option>
                  </select>
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={piiRedaction}
                    onChange={(e) => setPiiRedaction(e.target.checked)}
                  />
                  <span>Redact PII (Phone, Email, Card, Aadhaar/PAN)</span>
                </label>
              </div>
            </form>
          </CardContent>
        </Card>

        {/* Recent Meetings */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle>Recent Meetings</CardTitle>
            <Link
              href="/meetings"
              className="text-sm text-primary hover:underline"
            >
              View all
            </Link>
          </CardHeader>
          <CardContent>
            {meetingsQuery.isLoading ? (
              <div className="space-y-3">
                <Skeleton className="h-14 w-full" />
                <Skeleton className="h-14 w-full" />
              </div>
            ) : meetings.length === 0 ? (
              <p className="py-6 text-center text-sm text-muted-foreground">
                No meetings yet. Paste a meeting link above to send Vinxa!
              </p>
            ) : (
              <div className="divide-y">
                {meetings.slice(0, 6).map((m) => (
                  <Link
                    key={m.id}
                    href={`/meetings/${m.id}`}
                    className="flex flex-wrap items-center justify-between gap-2 py-3 transition-colors hover:bg-accent/50 px-2 rounded"
                  >
                    <div className="space-y-1">
                      <div className="font-medium">{m.title}</div>
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <PlatformPill platform={m.platform} />
                        <span>{new Date(m.created_at).toLocaleString()}</span>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {typeof m.health?.health_score === "number" && (
                        <Badge variant="outline">
                          Health {Math.round(m.health.health_score)}/100
                        </Badge>
                      )}
                      <StatusBadge status={m.status} />
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppShell>
  );
}
