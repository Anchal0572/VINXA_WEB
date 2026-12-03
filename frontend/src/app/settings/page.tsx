"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { useToast } from "@/components/providers";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

export default function SettingsPage() {
  const { toast } = useToast();
  const [botName, setBotName] = useState("Vinxa Notetaker");
  const [autoSend, setAutoSend] = useState(false);
  const [telegramHandle, setTelegramHandle] = useState("");
  const [slackWebhook, setSlackWebhook] = useState("");
  const [outputLanguage, setOutputLanguage] = useState<
    "en" | "hi" | "hinglish"
  >("en");
  const [piiRedaction, setPiiRedaction] = useState(false);
  const [piiKeepOriginal, setPiiKeepOriginal] = useState(false);

  useEffect(() => {
    const saved = window.localStorage.getItem("vinxa_settings");
    if (saved) {
      try {
        const parsed = JSON.parse(saved);
        if (parsed.botName) setBotName(parsed.botName);
        if (typeof parsed.autoSend === "boolean") setAutoSend(parsed.autoSend);
        if (parsed.telegramHandle) setTelegramHandle(parsed.telegramHandle);
        if (parsed.slackWebhook) setSlackWebhook(parsed.slackWebhook);
      } catch {
        // ignore
      }
    }
    api
      .getUserSettings()
      .then((s) => {
        setOutputLanguage(s.output_language);
        setPiiRedaction(s.pii_redaction_enabled);
        setPiiKeepOriginal(s.pii_keep_original);
      })
      .catch(() => {
        // ignore
      });
  }, []);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    window.localStorage.setItem(
      "vinxa_settings",
      JSON.stringify({ botName, autoSend, telegramHandle, slackWebhook })
    );
    try {
      await api.updateUserSettings({
        output_language: outputLanguage,
        pii_redaction_enabled: piiRedaction,
        pii_keep_original: piiKeepOriginal,
      });
      toast("Settings saved");
    } catch (err) {
      toast(
        err instanceof Error ? err.message : "Failed to save settings",
        "error"
      );
    }
  }

  return (
    <AppShell>
      <div className="mx-auto max-w-3xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
          <p className="text-sm text-muted-foreground">
            Configure your bot identity, email preferences, and team
            integrations.
          </p>
        </div>

        <form onSubmit={handleSave} className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Bot &amp; Email Preferences</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="botName" className="text-sm font-medium">
                  Meeting Bot Display Name
                </label>
                <Input
                  id="botName"
                  value={botName}
                  onChange={(e) => setBotName(e.target.value)}
                />
              </div>
              <label className="flex items-center gap-2.5 text-sm cursor-pointer">
                <input
                  type="checkbox"
                  checked={autoSend}
                  onChange={(e) => setAutoSend(e.target.checked)}
                />
                Automatically send personalised follow-up emails after each
                meeting
              </label>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Language &amp; Privacy (PII Redaction)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="outputLanguage" className="text-sm font-medium">
                  Output Language (Summaries, Emails &amp; Chat)
                </label>
                <select
                  id="outputLanguage"
                  value={outputLanguage}
                  onChange={(e) =>
                    setOutputLanguage(
                      e.target.value as "en" | "hi" | "hinglish"
                    )
                  }
                  className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm"
                >
                  <option value="en">English</option>
                  <option value="hi">Hindi (Devanagari)</option>
                  <option value="hinglish">Hinglish (Roman script)</option>
                </select>
              </div>
              <label className="flex items-center gap-2.5 text-sm cursor-pointer">
                <input
                  type="checkbox"
                  checked={piiRedaction}
                  onChange={(e) => setPiiRedaction(e.target.checked)}
                />
                Enable global PII redaction (masks phones, emails, cards,
                Aadhaar/PAN before LLM &amp; embeddings)
              </label>
              <label className="flex items-center gap-2.5 text-sm cursor-pointer">
                <input
                  type="checkbox"
                  checked={piiKeepOriginal}
                  onChange={(e) => setPiiKeepOriginal(e.target.checked)}
                />
                Keep encrypted original transcript at rest
              </label>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Integrations</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="telegram" className="text-sm font-medium">
                  Telegram Bot Chat ID (optional)
                </label>
                <Input
                  id="telegram"
                  placeholder="@vinxa_team_bot"
                  value={telegramHandle}
                  onChange={(e) => setTelegramHandle(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="slack" className="text-sm font-medium">
                  Slack Incoming Webhook URL (optional)
                </label>
                <Input
                  id="slack"
                  placeholder="https://hooks.slack.com/services/..."
                  value={slackWebhook}
                  onChange={(e) => setSlackWebhook(e.target.value)}
                />
              </div>
            </CardContent>
          </Card>

          <Button type="submit">Save Settings</Button>
        </form>
      </div>
    </AppShell>
  );
}
