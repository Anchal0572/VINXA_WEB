"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  ExternalLink,
  MessageSquare,
  Send,
  X,
} from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { formatMs } from "@/components/meeting-helpers";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  API_BASE_URL,
  USE_MOCK,
  api,
  getCsrfTokenFromCookie,
} from "@/lib/api/client";

interface Citation {
  meeting_id: string;
  meeting_title: string;
  speaker: string;
  start_ms: number;
  end_ms: number;
  quote: string;
}

interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  retrieval_debug?: Record<string, unknown>;
}

export default function GlobalChatPage() {
  const { toast } = useToast();
  const [scope, setScope] = useState<"all" | "selected">("all");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);

  const meetingsQuery = useQuery({
    queryKey: ["meetings"],
    queryFn: api.listMeetings,
  });

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    const q = input.trim();
    if (!q || streaming) return;

    setInput("");
    setMessages((prev) => [
      ...prev,
      { role: "user", content: q },
      { role: "assistant", content: "" },
    ]);
    setStreaming(true);

    try {
      if (USE_MOCK) {
        const mockAnswer =
          'Priya Nair stated: "We decided on $29 per seat for the starter tier with a 20% annual discount." [Q4 Pricing & Diarization Architecture - Priya Nair - 00:08]';
        setMessages((prev) => {
          const copy = [...prev];
          copy[copy.length - 1] = {
            role: "assistant",
            content: mockAnswer,
            citations: [
              {
                meeting_id: "11111111-1111-1111-1111-111111111111",
                meeting_title: "Q4 Pricing & Diarization Architecture",
                speaker: "Priya Nair",
                start_ms: 8000,
                end_ms: 11500,
                quote:
                  "We decided on $29 per seat for the starter tier with a 20% annual discount.",
              },
            ],
            retrieval_debug: {
              intent: "speaker-specific",
              vector_hits: 3,
              fts_hits: 2,
            },
          };
          return copy;
        });
        return;
      }

      let sid = sessionId;
      if (!sid) {
        const created = await api.createChatSession({
          title: q.slice(0, 48),
          scope:
            scope === "selected" && selectedIds.length > 0 ? "selected" : "all",
          meeting_ids: scope === "selected" ? selectedIds : [],
        });
        sid = created.id;
        setSessionId(sid);
      }

      const csrfToken = getCsrfTokenFromCookie();
      const resp = await fetch(
        `${API_BASE_URL}/api/chat/sessions/${sid}/messages`,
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

      if (!resp.ok || !resp.body) {
        throw new Error(`Chat request failed (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";

        for (const frame of frames) {
          const lines = frame.split("\n");
          const eventLine = lines.find((l) => l.startsWith("event:"));
          const dataLine = lines.find((l) => l.startsWith("data:"));
          if (!eventLine || !dataLine) continue;

          const eventType = eventLine.slice(6).trim();
          const data = JSON.parse(dataLine.slice(5).trim());

          if (eventType === "token") {
            setMessages((prev) => {
              const copy = [...prev];
              const last = copy[copy.length - 1];
              copy[copy.length - 1] = {
                ...last,
                content: last.content + data.token,
              };
              return copy;
            });
          } else if (eventType === "done") {
            setMessages((prev) => {
              const copy = [...prev];
              copy[copy.length - 1] = {
                role: "assistant",
                content: data.answer,
                citations: data.citations || [],
                retrieval_debug: data.retrieval_debug || {},
              };
              return copy;
            });
          }
        }
      }
    } catch (err) {
      toast(
        err instanceof Error ? err.message : "Failed to send message",
        "error"
      );
    } finally {
      setStreaming(false);
    }
  }

  return (
    <AppShell>
      <div className="mx-auto flex max-w-6xl gap-4">
        <div className="flex-1 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-2xl font-bold tracking-tight">Ask Vinxa</h1>
              <p className="text-sm text-muted-foreground">
                Cross-meeting RAG chat with speaker-attributed citations.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <select
                aria-label="Chat scope"
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={scope}
                onChange={(e) => {
                  setScope(e.target.value as "all" | "selected");
                  setSessionId(null);
                }}
              >
                <option value="all">All Meetings</option>
                <option value="selected">Selected Meetings</option>
              </select>
            </div>
          </div>

          {scope === "selected" && (
            <Card>
              <CardContent className="flex flex-wrap gap-2 p-3">
                {(meetingsQuery.data || []).map((m) => {
                  const checked = selectedIds.includes(m.id);
                  return (
                    <label
                      key={m.id}
                      className="flex cursor-pointer items-center gap-1.5 rounded border px-2.5 py-1 text-xs"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          setSessionId(null);
                          setSelectedIds((prev) =>
                            e.target.checked
                              ? [...prev, m.id]
                              : prev.filter((id) => id !== m.id)
                          );
                        }}
                      />
                      {m.title}
                    </label>
                  );
                })}
              </CardContent>
            </Card>
          )}

          <Card className="flex min-h-[460px] flex-col">
            <CardContent className="flex-1 space-y-4 overflow-y-auto p-4">
              {messages.length === 0 ? (
                <div className="flex h-full flex-col items-center justify-center py-16 text-center text-muted-foreground">
                  <MessageSquare className="mb-3 h-8 w-8 opacity-50" />
                  <p className="text-sm">
                    Try asking: &ldquo;What did Priya decide about
                    pricing?&rdquo;
                  </p>
                </div>
              ) : (
                messages.map((msg, idx) => (
                  <div
                    key={idx}
                    className={`space-y-2 ${
                      msg.role === "user" ? "ml-auto max-w-xl" : "max-w-2xl"
                    }`}
                  >
                    <div
                      className={`rounded-lg p-3 text-sm leading-relaxed ${
                        msg.role === "user"
                          ? "bg-primary text-primary-foreground"
                          : "bg-muted text-foreground"
                      }`}
                    >
                      {msg.content || (streaming ? "..." : "")}
                    </div>

                    {msg.citations && msg.citations.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {msg.citations.map((cit, cIdx) => (
                          <button
                            key={cIdx}
                            type="button"
                            onClick={() => setActiveCitation(cit)}
                            className="inline-flex items-center gap-1 rounded-full border bg-card px-2.5 py-0.5 text-xs font-medium hover:border-primary"
                          >
                            [{cit.meeting_title} - {cit.speaker} -{" "}
                            {formatMs(cit.start_ms)}]
                          </button>
                        ))}
                      </div>
                    )}

                    {msg.retrieval_debug &&
                      Object.keys(msg.retrieval_debug).length > 0 && (
                        <details className="rounded border bg-card/50 px-3 py-1.5 text-xs text-muted-foreground">
                          <summary className="flex cursor-pointer items-center gap-1 font-medium">
                            <ChevronDown className="h-3.5 w-3.5" />
                            Retrieval details
                          </summary>
                          <pre className="mt-2 overflow-x-auto text-[11px]">
                            {JSON.stringify(msg.retrieval_debug, null, 2)}
                          </pre>
                        </details>
                      )}
                  </div>
                ))
              )}
            </CardContent>

            <form onSubmit={handleSend} className="flex gap-2 border-t p-3">
              <Input
                aria-label="Ask Vinxa"
                placeholder="Ask which meeting had what conversation..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
              />
              <Button type="submit" disabled={streaming}>
                <Send className="h-4 w-4" />
              </Button>
            </form>
          </Card>
        </div>

        {/* Citation Side Panel */}
        {activeCitation && (
          <Card className="w-80 shrink-0 self-start">
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm">Citation Context</CardTitle>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setActiveCitation(null)}
                aria-label="Close citation panel"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <div className="space-y-1">
                <div className="font-semibold">
                  {activeCitation.meeting_title}
                </div>
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant="secondary">{activeCitation.speaker}</Badge>
                  <span>
                    {formatMs(activeCitation.start_ms)} –{" "}
                    {formatMs(activeCitation.end_ms)}
                  </span>
                </div>
              </div>
              <blockquote className="rounded border-l-2 border-primary bg-muted p-2.5 text-xs italic">
                &ldquo;{activeCitation.quote}&rdquo;
              </blockquote>
              <Link
                href={`/meetings/${activeCitation.meeting_id}`}
                className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
              >
                Open meeting &amp; play from {formatMs(activeCitation.start_ms)}
                <ExternalLink className="h-3 w-3" />
              </Link>
            </CardContent>
          </Card>
        )}
      </div>
    </AppShell>
  );
}
