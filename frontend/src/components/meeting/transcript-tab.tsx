"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bookmark, Radio, Search } from "lucide-react";
import { formatMs } from "@/components/meeting-helpers";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { API_BASE_URL, USE_MOCK, api } from "@/lib/api/client";
import type { TranscriptPageResponse } from "@/lib/api/mock-data";

type SegmentItem = TranscriptPageResponse["items"][number];

const SPEAKER_COLORS = [
  "bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30",
  "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  "bg-purple-500/15 text-purple-700 dark:text-purple-300 border-purple-500/30",
  "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30",
];

function getSpeakerColor(name: string): string {
  let hash = 0;
  for (let i = 0; i < name.length; i++)
    hash = (hash * 31 + name.charCodeAt(i)) | 0;
  return SPEAKER_COLORS[Math.abs(hash) % SPEAKER_COLORS.length];
}

function highlightText(text: string, query: string): React.ReactNode {
  if (!query.trim()) return text;
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = text.split(new RegExp(`(${escaped})`, "gi"));
  return parts.map((part, i) =>
    part.toLowerCase() === query.toLowerCase() ? (
      <mark key={i} className="rounded bg-yellow-300/70 px-0.5 text-black">
        {part}
      </mark>
    ) : (
      part
    )
  );
}

export function TranscriptTab({
  meetingId,
  meetingStatus,
  initialItems,
  currentTimeMs,
  onSeekMs,
}: {
  meetingId: string;
  meetingStatus: string;
  initialItems: SegmentItem[];
  currentTimeMs: number;
  onSeekMs: (ms: number) => void;
}) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [liveItems, setLiveItems] = useState<SegmentItem[]>(initialItems);
  const [isLiveConnected, setIsLiveConnected] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const highlightsQuery = useQuery({
    queryKey: ["meeting-soundbites", meetingId],
    queryFn: () => api.listSoundbites(meetingId),
  });

  const highlightMutation = useMutation({
    mutationFn: (seg: SegmentItem) =>
      api.createSoundbite(meetingId, {
        start_ms: seg.start_ms,
        end_ms: seg.end_ms,
        title: `${seg.speaker_name} @ ${formatMs(seg.start_ms)}`,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["meeting-soundbites", meetingId],
      });
      toast("Moment highlighted");
    },
  });

  useEffect(() => {
    setLiveItems(initialItems);
  }, [initialItems]);

  const isInProgress = ["joining", "in_call", "processing"].includes(
    meetingStatus
  );

  useEffect(() => {
    if (USE_MOCK || !isInProgress) {
      setIsLiveConnected(false);
      return;
    }

    const es = new EventSource(
      `${API_BASE_URL}/api/meetings/${meetingId}/live`
    );
    es.onopen = () => setIsLiveConnected(true);
    es.addEventListener("segment", (event) => {
      try {
        const seg = JSON.parse((event as MessageEvent).data) as SegmentItem;
        setLiveItems((prev) => {
          const idx = prev.findIndex((p) => p.id === seg.id);
          if (idx >= 0) {
            const copy = [...prev];
            copy[idx] = seg;
            return copy;
          }
          return [...prev, seg].sort((a, b) => a.start_ms - b.start_ms);
        });
        bottomRef.current?.scrollIntoView({ behavior: "smooth" });
      } catch {
        // ignore malformed SSE frame
      }
    });
    es.addEventListener("done", () => {
      setIsLiveConnected(false);
      es.close();
    });
    es.onerror = () => {
      setIsLiveConnected(false);
      es.close();
    };
    return () => es.close();
  }, [meetingId, isInProgress]);

  const filtered = useMemo(() => {
    if (!search.trim()) return liveItems;
    const q = search.toLowerCase();
    return liveItems.filter(
      (s) =>
        s.text.toLowerCase().includes(q) ||
        s.speaker_name.toLowerCase().includes(q)
    );
  }, [liveItems, search]);

  // Group adjacent overlap_group_id items so overlapping speakers render side-by-side
  const blocks = useMemo(() => {
    const out: Array<
      | { type: "single"; item: SegmentItem }
      | {
          type: "overlap";
          groupId: string;
          overlapType: string;
          items: SegmentItem[];
        }
    > = [];
    const seenGroups = new Set<string>();

    for (const item of filtered) {
      if (item.is_overlap && item.overlap_group_id) {
        if (seenGroups.has(item.overlap_group_id)) continue;
        seenGroups.add(item.overlap_group_id);
        const groupItems = filtered.filter(
          (x) => x.overlap_group_id === item.overlap_group_id
        );
        if (groupItems.length > 1) {
          out.push({
            type: "overlap",
            groupId: item.overlap_group_id,
            overlapType: item.overlap_type || "overlap",
            items: groupItems,
          });
          continue;
        }
      }
      out.push({ type: "single", item });
    }
    return out;
  }, [filtered]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
          <Input
            aria-label="Search in transcript"
            className="pl-9"
            placeholder="Search transcript or speaker..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        {(isLiveConnected || isInProgress) && (
          <Badge variant="success" className="gap-1.5">
            <Radio className="h-3 w-3 animate-pulse" />
            LIVE
          </Badge>
        )}
      </div>

      {(highlightsQuery.data || []).length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 rounded-lg border bg-muted/30 p-2">
          <span className="flex items-center gap-1 px-1 text-xs font-medium text-muted-foreground">
            <Bookmark className="h-3 w-3 text-amber-500" />
            Highlights:
          </span>
          {(highlightsQuery.data || []).map((clip) => (
            <button
              key={clip.id}
              type="button"
              onClick={() => onSeekMs(clip.start_ms)}
              className="rounded-full border bg-background px-2.5 py-0.5 text-xs hover:bg-accent"
            >
              {clip.title}
            </button>
          ))}
        </div>
      )}

      {blocks.length === 0 ? (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          {isInProgress
            ? "Waiting for speakers to talk... Live transcript will appear here."
            : "No transcript segments found."}
        </div>
      ) : (
        <div className="space-y-3">
          {blocks.map((block) => {
            if (block.type === "overlap") {
              return (
                <div
                  key={block.groupId}
                  className="rounded-lg border border-amber-500/40 bg-amber-500/5 p-3 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <Badge variant="warning" className="uppercase text-[10px]">
                      {block.overlapType}
                    </Badge>
                    <span className="text-xs text-muted-foreground">
                      Overlapping speech · {formatMs(block.items[0].start_ms)}
                    </span>
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    {block.items.map((item) => {
                      const active =
                        currentTimeMs >= item.start_ms &&
                        currentTimeMs <= item.end_ms;
                      return (
                        <button
                          key={
                            item.id || `${item.start_ms}-${item.speaker_name}`
                          }
                          type="button"
                          onClick={() => onSeekMs(item.start_ms)}
                          className={`rounded-md border p-3 text-left transition-colors hover:bg-accent/50 ${
                            active
                              ? "ring-2 ring-primary bg-accent/40"
                              : "bg-card"
                          }`}
                        >
                          <div className="mb-1 flex items-center justify-between gap-2">
                            <span
                              className={`rounded border px-2 py-0.5 text-xs font-medium ${getSpeakerColor(
                                item.speaker_name
                              )}`}
                            >
                              {item.speaker_name}
                            </span>
                            <span className="flex items-center gap-1 text-xs text-muted-foreground">
                              {item.speaker_confidence < 0.7 && (
                                <span
                                  title={`Low confidence (${Math.round(item.speaker_confidence * 100)}%)`}
                                >
                                  <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                                </span>
                              )}
                              {formatMs(item.start_ms)}
                              <span
                                role="button"
                                tabIndex={0}
                                title="Highlight moment"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  highlightMutation.mutate(item);
                                }}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.stopPropagation();
                                    highlightMutation.mutate(item);
                                  }
                                }}
                                className="rounded p-0.5 hover:bg-accent hover:text-amber-500"
                              >
                                <Bookmark className="h-3.5 w-3.5" />
                              </span>
                            </span>
                          </div>
                          <p className="text-sm leading-relaxed">
                            {highlightText(item.text, search)}
                          </p>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            }

            const item = block.item;
            const active =
              currentTimeMs >= item.start_ms && currentTimeMs <= item.end_ms;
            return (
              <button
                key={item.id || `${item.start_ms}-${item.speaker_name}`}
                type="button"
                onClick={() => onSeekMs(item.start_ms)}
                className={`w-full rounded-lg border p-3 text-left transition-colors hover:bg-accent/40 ${
                  active ? "ring-2 ring-primary bg-accent/30" : "bg-card"
                }`}
              >
                <div className="mb-1 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span
                      className={`rounded border px-2 py-0.5 text-xs font-medium ${getSpeakerColor(
                        item.speaker_name
                      )}`}
                    >
                      {item.speaker_name}
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      {item.speaker_source}
                    </span>
                    {!item.is_final && <Badge variant="outline">partial</Badge>}
                  </div>
                  <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    {item.speaker_confidence < 0.7 && (
                      <span
                        title={`Low speaker confidence (${Math.round(
                          item.speaker_confidence * 100
                        )}%)`}
                      >
                        <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                      </span>
                    )}
                    {formatMs(item.start_ms)}
                    <span
                      role="button"
                      tabIndex={0}
                      title="Highlight moment"
                      onClick={(e) => {
                        e.stopPropagation();
                        highlightMutation.mutate(item);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.stopPropagation();
                          highlightMutation.mutate(item);
                        }
                      }}
                      className="rounded p-0.5 hover:bg-accent hover:text-amber-500"
                    >
                      <Bookmark className="h-3.5 w-3.5" />
                    </span>
                  </span>
                </div>
                <p className="text-sm leading-relaxed">
                  {highlightText(item.text, search)}
                </p>
              </button>
            );
          })}
          <div ref={bottomRef} />
        </div>
      )}
    </div>
  );
}
