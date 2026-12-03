"use client";

import React, { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { Lock, Share2 } from "lucide-react";
import { formatMs, PlatformPill } from "@/components/meeting-helpers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

export default function SharedMeetingPage() {
  const params = useParams<{ token: string }>();
  const token = params.token;

  const [password, setPassword] = useState("");
  const [needsPassword, setNeedsPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<Awaited<
    ReturnType<typeof api.accessSharedMeeting>
  > | null>(null);

  async function loadShare(pwd?: string) {
    setError(null);
    try {
      const res = await api.accessSharedMeeting(token, pwd);
      setData(res);
      setNeedsPassword(false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Unable to load notes";
      if (msg.toLowerCase().includes("password")) {
        setNeedsPassword(true);
      } else {
        setError(msg);
      }
    }
  }

  useEffect(() => {
    if (token) void loadShare();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  if (needsPassword) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-background p-6">
        <Card className="w-full max-w-md">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-lg">
              <Lock className="h-5 w-5 text-primary" />
              Protected Meeting Notes
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Input
              type="password"
              placeholder="Enter share password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            {error && <p className="text-xs text-destructive">{error}</p>}
            <Button className="w-full" onClick={() => loadShare(password)}>
              Unlock Notes
            </Button>
          </CardContent>
        </Card>
      </main>
    );
  }

  if (error) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-background p-6">
        <Card className="w-full max-w-md">
          <CardContent className="py-8 text-center text-sm text-destructive">
            {error}
          </CardContent>
        </Card>
      </main>
    );
  }

  if (!data) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-background p-6 text-sm text-muted-foreground">
        Loading shared meeting notes...
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-background p-6 text-foreground">
      <div className="mx-auto max-w-4xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Share2 className="h-3.5 w-3.5" />
              VINXA · Read-Only Shared Notes
            </div>
            <h1 className="text-2xl font-bold">{data.meeting.title}</h1>
            <div className="flex flex-wrap items-center gap-2">
              <PlatformPill platform={data.meeting.platform} />
              {typeof data.meeting.health?.score === "number" && (
                <Badge variant="outline">
                  Health {data.meeting.health.score}/100
                </Badge>
              )}
              {data.meeting.created_at && (
                <span className="text-xs text-muted-foreground">
                  {new Date(data.meeting.created_at).toLocaleString()}
                </span>
              )}
            </div>
          </div>
        </div>

        {data.summary && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Summary &amp; Decisions
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 text-sm">
              <p>{data.summary.tldr}</p>
              {data.summary.decisions && data.summary.decisions.length > 0 && (
                <div>
                  <h3 className="mb-1 font-semibold">Decisions</h3>
                  <ul className="list-disc space-y-1 pl-5">
                    {data.summary.decisions.map((d, i) => (
                      <li key={i}>
                        {d.text}{" "}
                        {d.decided_by && (
                          <span className="text-xs text-muted-foreground">
                            ({d.decided_by})
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {data.action_items && data.action_items.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Action Items</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              {data.action_items.map((ai) => (
                <div
                  key={ai.id}
                  className="flex items-center justify-between rounded border p-2.5"
                >
                  <div>
                    <div className="font-medium">{ai.description}</div>
                    <div className="text-xs text-muted-foreground">
                      Owner: {ai.owner_name}
                      {ai.due_date ? ` · Due: ${ai.due_date}` : ""}
                    </div>
                  </div>
                  <Badge variant="secondary">{ai.status}</Badge>
                </div>
              ))}
            </CardContent>
          </Card>
        )}

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Transcript</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {data.segments.map((seg, idx) => (
              <div key={idx} className="rounded border p-3 text-sm">
                <div className="mb-1 flex items-center justify-between text-xs text-muted-foreground">
                  <span className="font-semibold text-foreground">
                    {seg.speaker_name}
                  </span>
                  <span>{formatMs(seg.start_ms)}</span>
                </div>
                <p>{seg.text}</p>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
