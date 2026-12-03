"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Bot, Play, ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

export default function HomePage() {
  const router = useRouter();
  const [meetingUrl, setMeetingUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [replaying, setReplaying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSendBot = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const trimmed = meetingUrl.trim();
    if (!trimmed) {
      setError("Paste a Google Meet, Zoom, or Microsoft Teams link first.");
      return;
    }
    setSubmitting(true);
    try {
      const created = await api.createMeeting({ meeting_url: trimmed });
      router.push(`/meetings/${created.id}`);
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Could not send Vinxa bot.";
      setError(
        `${msg} Try "Replay demo meeting" below for an offline walkthrough.`
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleReplayDemo = async () => {
    setError(null);
    setReplaying(true);
    try {
      const created = await api.replayDemoMeeting();
      router.push(`/meetings/${created.id}`);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not start demo replay. Check that the backend is running."
      );
    } finally {
      setReplaying(false);
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-background p-6 text-foreground">
      <div className="w-full max-w-xl space-y-6 text-center">
        <div className="inline-flex items-center rounded-full border px-3 py-1 text-xs font-medium text-muted-foreground">
          VINXA · AI Meeting Intelligence
        </div>
        <h1 className="text-4xl font-bold tracking-tight sm:text-5xl">VINXA</h1>
        <p className="text-base text-muted-foreground sm:text-lg">
          Live meeting memory with speaker-attributed transcripts, commitments,
          and cited answers.
        </p>

        <form
          onSubmit={handleSendBot}
          className="rounded-xl border bg-card p-4 text-left shadow-sm space-y-3"
        >
          <label
            htmlFor="landing-meeting-url"
            className="flex items-center gap-2 text-sm font-medium"
          >
            <Bot className="h-4 w-4 text-primary" />
            Send Vinxa to a meeting
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id="landing-meeting-url"
              type="url"
              placeholder="https://meet.google.com/abc-defg-hij"
              value={meetingUrl}
              onChange={(e) => setMeetingUrl(e.target.value)}
              className="flex-1"
            />
            <Button type="submit" disabled={submitting}>
              {submitting ? "Sending..." : "Send Bot"}
            </Button>
          </div>
          {error && <p className="text-xs text-destructive">{error}</p>}
        </form>

        <div className="flex flex-wrap items-center justify-center gap-3">
          <Button
            type="button"
            variant="secondary"
            onClick={handleReplayDemo}
            disabled={replaying}
            className="gap-1.5"
          >
            <Play className="h-4 w-4" />
            {replaying ? "Starting replay..." : "Replay demo meeting"}
          </Button>
          <Link href="/dashboard">
            <Button className="gap-1.5">
              Open Dashboard
              <ArrowRight className="h-4 w-4" />
            </Button>
          </Link>
          <Link href="/benchmark">
            <Button variant="outline">Benchmark</Button>
          </Link>
          <Link href="/login">
            <Button variant="outline">Sign In</Button>
          </Link>
        </div>
      </div>
    </main>
  );
}
