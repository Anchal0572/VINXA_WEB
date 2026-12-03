"use client";

import React from "react";
import { formatMs } from "@/components/meeting-helpers";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { SummaryRead, TranscriptPageResponse } from "@/lib/api/mock-data";

interface SpeakerStat {
  speaker_name: string;
  talk_time_sec: number;
  speaking_share_pct: number;
  interruptions_initiated: number;
}

const DONUT_COLORS = ["#3b82f6", "#10b981", "#8b5cf6", "#f59e0b", "#ef4444"];

export function AnalyticsTab({
  stats,
  segments,
  summary,
}: {
  stats: Record<string, unknown> | undefined;
  segments: TranscriptPageResponse["items"];
  summary: SummaryRead | null;
}) {
  const speakers = (stats?.speakers as SpeakerStat[] | undefined) || [];
  const overlapSummary =
    (stats?.overlap_summary as Record<string, number> | undefined) || {};
  const longest =
    (stats?.longest_monologue as {
      speaker_name?: string;
      duration_sec?: number;
    }) || {};
  const sentiment =
    (summary?.sentiment as {
      overall?: string;
      by_speaker?: Array<{
        speaker_name: string;
        sentiment: string;
        score: number;
      }>;
    }) || {};

  const maxEndMs = Math.max(1, ...segments.map((s) => s.end_ms));

  // Build SVG conic-gradient donut
  let runningPct = 0;
  const gradientStops = speakers.map((sp, i) => {
    const start = runningPct;
    runningPct += sp.speaking_share_pct;
    const color = DONUT_COLORS[i % DONUT_COLORS.length];
    return `${color} ${start}% ${runningPct}%`;
  });
  const donutBg =
    gradientStops.length > 0
      ? `conic-gradient(${gradientStops.join(", ")})`
      : "#e2e8f0";

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-muted-foreground">
              Overlap Groups
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {overlapSummary.total_groups ?? 0}
            </div>
            <p className="text-xs text-muted-foreground">
              {overlapSummary.interruptions ?? 0} interruptions ·{" "}
              {overlapSummary.backchannels ?? 0} backchannels ·{" "}
              {overlapSummary.crosstalk ?? 0} crosstalk
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-muted-foreground">
              Longest Monologue
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {longest.duration_sec ?? 0}s
            </div>
            <p className="text-xs text-muted-foreground">
              {longest.speaker_name || "—"}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-muted-foreground">
              Overall Sentiment
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold capitalize">
              {sentiment.overall || "neutral"}
            </div>
            <p className="text-xs text-muted-foreground">
              AI-assessed meeting tone
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Talk-time Donut + Legend */}
      <Card>
        <CardHeader>
          <CardTitle>Talk-Time Share</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-8">
          <div
            className="relative h-36 w-36 rounded-full"
            style={{ background: donutBg }}
            aria-label="Talk time distribution donut"
          >
            <div className="absolute inset-5 rounded-full bg-card" />
          </div>
          <div className="flex-1 space-y-2 min-w-[220px]">
            {speakers.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No speaker analytics available yet.
              </p>
            ) : (
              speakers.map((sp, i) => (
                <div
                  key={sp.speaker_name}
                  className="flex items-center justify-between text-sm"
                >
                  <div className="flex items-center gap-2">
                    <span
                      className="h-3 w-3 rounded-full"
                      style={{
                        backgroundColor: DONUT_COLORS[i % DONUT_COLORS.length],
                      }}
                    />
                    <span className="font-medium">{sp.speaker_name}</span>
                  </div>
                  <div className="text-muted-foreground">
                    {sp.speaking_share_pct}% ({sp.talk_time_sec}s) ·{" "}
                    {sp.interruptions_initiated} int.
                  </div>
                </div>
              ))
            )}
          </div>
        </CardContent>
      </Card>

      {/* Horizontal Swimlane Timeline */}
      <Card>
        <CardHeader>
          <CardTitle>
            Speaker Swimlane Timeline (Overlaps Highlighted)
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {speakers.map((sp, idx) => {
            const spSegs = segments.filter(
              (s) => s.speaker_name === sp.speaker_name
            );
            return (
              <div key={sp.speaker_name} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="font-medium">{sp.speaker_name}</span>
                  <span className="text-muted-foreground">
                    {formatMs(maxEndMs)}
                  </span>
                </div>
                <div className="relative h-6 w-full rounded bg-muted overflow-hidden">
                  {spSegs.map((seg) => {
                    const leftPct = (seg.start_ms / maxEndMs) * 100;
                    const widthPct = Math.max(
                      1.5,
                      ((seg.end_ms - seg.start_ms) / maxEndMs) * 100
                    );
                    return (
                      <div
                        key={seg.id || `${seg.start_ms}-${seg.end_ms}`}
                        title={`${seg.speaker_name}: ${formatMs(seg.start_ms)} - ${formatMs(
                          seg.end_ms
                        )}${seg.is_overlap ? " (Overlap)" : ""}`}
                        className={`absolute top-1 bottom-1 rounded ${
                          seg.is_overlap ? "ring-2 ring-amber-400" : ""
                        }`}
                        style={{
                          left: `${leftPct}%`,
                          width: `${widthPct}%`,
                          backgroundColor:
                            DONUT_COLORS[idx % DONUT_COLORS.length],
                        }}
                      />
                    );
                  })}
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>

      {/* Per-speaker Sentiment */}
      {sentiment.by_speaker && sentiment.by_speaker.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Per-Speaker Sentiment</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-3">
            {sentiment.by_speaker.map((s) => (
              <div
                key={s.speaker_name}
                className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
              >
                <span className="font-medium">{s.speaker_name}</span>
                <Badge variant="secondary" className="capitalize">
                  {s.sentiment}
                </Badge>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
