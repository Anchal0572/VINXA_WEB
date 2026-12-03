"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Mic, Monitor, Square } from "lucide-react";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { API_BASE_URL, api } from "@/lib/api/client";

type CaptureSource = "mic" | "tab" | "both";

interface LiveLine {
  id: string;
  speaker_name: string;
  start_ms: number;
  text: string;
  is_final: boolean;
}

export function BrowserRecorder() {
  const router = useRouter();
  const { toast } = useToast();

  const [source, setSource] = useState<CaptureSource>("both");
  const [title, setTitle] = useState("");
  const [speakerName, setSpeakerName] = useState("Anchal Keshri");
  const [language, setLanguage] = useState<"auto" | "en" | "hi" | "hinglish">(
    "auto"
  );
  const [recording, setRecording] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [meetingId, setMeetingId] = useState<string | null>(null);
  const [lines, setLines] = useState<LiveLine[]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamsRef = useRef<MediaStream[]>([]);
  const audioCtxRef = useRef<AudioContext | null>(null);

  useEffect(() => {
    if (!recording) return;
    const timer = setInterval(() => setElapsedSec((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [recording]);

  async function startRecording() {
    if (recording) return;
    setLines([]);
    setElapsedSec(0);

    try {
      const capturedStreams: MediaStream[] = [];
      let micStream: MediaStream | null = null;
      let tabStream: MediaStream | null = null;

      if (source === "mic" || source === "both") {
        micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        capturedStreams.push(micStream);
      }
      if (source === "tab" || source === "both") {
        tabStream = await navigator.mediaDevices.getDisplayMedia({
          audio: true,
          video: true,
        });
        // Keep audio track; video track is only needed for getDisplayMedia permission
        if (tabStream.getAudioTracks().length === 0) {
          toast(
            "No tab audio detected — tick 'Share tab audio' in the browser prompt.",
            "error"
          );
        }
        capturedStreams.push(tabStream);
      }

      streamsRef.current = capturedStreams;

      const audioCtx = new AudioContext();
      audioCtxRef.current = audioCtx;
      const dest = audioCtx.createMediaStreamDestination();

      if (micStream && micStream.getAudioTracks().length > 0) {
        audioCtx.createMediaStreamSource(micStream).connect(dest);
      }
      if (tabStream && tabStream.getAudioTracks().length > 0) {
        audioCtx.createMediaStreamSource(tabStream).connect(dest);
      }

      const created = await api.createBrowserSession({
        title: title.trim() || `Browser Recording (${source})`,
        language,
        speaker_name: speakerName.trim() || "Speaker 1",
      });
      setMeetingId(created.id);

      const wsBase = API_BASE_URL.replace(/^http/i, "ws");
      const wsUrl = `${wsBase}/ws/meetings/${created.id}/audio?speaker=${encodeURIComponent(
        speakerName.trim() || "Speaker 1"
      )}`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "transcript") {
            setLines((prev) => {
              const idx = prev.findIndex((l) => l.id === msg.id);
              const next: LiveLine = {
                id: msg.id,
                speaker_name: msg.speaker_name,
                start_ms: msg.start_ms,
                text: msg.text,
                is_final: msg.is_final,
              };
              if (idx >= 0) {
                const copy = [...prev];
                copy[idx] = next;
                return copy;
              }
              return [...prev, next];
            });
          }
        } catch {
          // ignore non-JSON messages
        }
      };

      await new Promise<void>((resolve, reject) => {
        ws.onopen = () => resolve();
        ws.onerror = () =>
          reject(new Error("Audio WebSocket failed to connect"));
      });

      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : "audio/webm";
      const recorder = new MediaRecorder(dest.stream, { mimeType });
      recorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0 && ws.readyState === WebSocket.OPEN) {
          ws.send(ev.data);
        }
      };
      recorder.start(500);
      setRecording(true);
      toast("Live browser recording started");
    } catch (err) {
      streamsRef.current.forEach((s) => s.getTracks().forEach((t) => t.stop()));
      streamsRef.current = [];
      toast(
        err instanceof Error ? err.message : "Could not start recording",
        "error"
      );
    }
  }

  async function stopRecording() {
    if (!recording || stopping) return;
    setStopping(true);
    try {
      recorderRef.current?.stop();
      streamsRef.current.forEach((s) => s.getTracks().forEach((t) => t.stop()));
      streamsRef.current = [];
      await audioCtxRef.current?.close();
      audioCtxRef.current = null;

      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "stop" }));
        wsRef.current.close();
      }
      if (meetingId) {
        await api.stopBrowserSession(meetingId);
        toast("Recording stopped — summary & PDF email sent automatically!");
        router.push(`/meetings/${meetingId}`);
      }
    } catch (err) {
      toast(
        err instanceof Error ? err.message : "Error stopping recording",
        "error"
      );
    } finally {
      setRecording(false);
      setStopping(false);
    }
  }

  function handleSpeakerChange(nextName: string) {
    setSpeakerName(nextName);
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({ type: "speaker", name: nextName || "Speaker 1" })
      );
    }
  }

  return (
    <Card className="border-emerald-500/30">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
        <CardTitle className="flex items-center gap-2 text-lg">
          <Mic className="h-5 w-5 text-emerald-500" />
          Record Mic / Browser Tab (No Bot Needed)
        </CardTitle>
        {recording && (
          <Badge variant="destructive" className="gap-1.5 animate-pulse">
            REC · {Math.floor(elapsedSec / 60)}:
            {String(elapsedSec % 60).padStart(2, "0")}
          </Badge>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-3 md:grid-cols-12">
          <div className="md:col-span-4">
            <Input
              aria-label="Recording title"
              placeholder="Meeting title (optional)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={recording}
            />
          </div>
          <div className="md:col-span-3">
            <Input
              aria-label="Active speaker label"
              placeholder="Active speaker name"
              value={speakerName}
              onChange={(e) => handleSpeakerChange(e.target.value)}
            />
          </div>
          <div className="md:col-span-3 flex gap-1">
            {(
              [
                ["both", "Mic + Tab"],
                ["mic", "Mic"],
                ["tab", "Tab"],
              ] as const
            ).map(([val, label]) => (
              <Button
                key={val}
                type="button"
                size="sm"
                variant={source === val ? "default" : "outline"}
                onClick={() => setSource(val)}
                disabled={recording}
                className="flex-1 text-xs"
              >
                {val === "tab" && <Monitor className="mr-1 h-3 w-3" />}
                {label}
              </Button>
            ))}
          </div>
          <div className="md:col-span-2">
            {!recording ? (
              <Button type="button" className="w-full" onClick={startRecording}>
                <Mic className="mr-1.5 h-4 w-4" />
                Record
              </Button>
            ) : (
              <Button
                type="button"
                variant="outline"
                className="w-full border-destructive text-destructive"
                onClick={stopRecording}
                disabled={stopping}
              >
                <Square className="mr-1.5 h-3.5 w-3.5" />
                {stopping ? "Saving..." : "Stop"}
              </Button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <label className="flex items-center gap-1.5">
            <span>Language:</span>
            <select
              aria-label="Browser recording language"
              value={language}
              onChange={(e) =>
                setLanguage(e.target.value as "auto" | "en" | "hi" | "hinglish")
              }
              disabled={recording}
              className="h-7 rounded border bg-background px-2 text-xs text-foreground"
            >
              <option value="auto">Auto (Multi)</option>
              <option value="en">English</option>
              <option value="hi">Hindi</option>
              <option value="hinglish">Hinglish</option>
            </select>
          </label>
          <span>
            Streams live WebM/Opus audio via WebSocket (&lt;2s lag) on Chrome
            &amp; Edge.
          </span>
        </div>

        {lines.length > 0 && (
          <div className="max-h-40 overflow-auto rounded-lg border bg-muted/30 p-3 space-y-1.5 text-xs">
            {lines.slice(-6).map((l) => (
              <div key={l.id}>
                <span className="font-semibold text-primary">
                  {l.speaker_name}:{" "}
                </span>
                <span>{l.text}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
