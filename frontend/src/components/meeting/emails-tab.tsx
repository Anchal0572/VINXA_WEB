"use client";

import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, Send } from "lucide-react";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

export function EmailsTab({ meetingId }: { meetingId: string }) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [toEmailDraft, setToEmailDraft] = useState("");
  const [subjectDraft, setSubjectDraft] = useState("");

  const emailsQuery = useQuery({
    queryKey: ["meeting-emails", meetingId],
    queryFn: () => api.listMeetingEmails(meetingId),
  });

  const generateMutation = useMutation({
    mutationFn: () => api.generateMeetingEmails(meetingId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["meeting-emails", meetingId],
      });
      toast("Personalised email drafts generated");
    },
    onError: (err) =>
      toast(err instanceof Error ? err.message : "Failed to generate", "error"),
  });

  const updateMutation = useMutation({
    mutationFn: ({
      id,
      to_email,
      subject,
    }: {
      id: string;
      to_email: string;
      subject: string;
    }) => api.updateEmailDraft(id, { to_email, subject }),
    onSuccess: () => {
      setEditingId(null);
      queryClient.invalidateQueries({
        queryKey: ["meeting-emails", meetingId],
      });
      toast("Draft updated");
    },
  });

  const sendMutation = useMutation({
    mutationFn: (ids?: string[]) => api.sendMeetingEmails(meetingId, ids),
    onSuccess: (res) => {
      queryClient.invalidateQueries({
        queryKey: ["meeting-emails", meetingId],
      });
      if (res.failed_count > 0) {
        toast(
          `Sent ${res.sent_count}, failed ${res.failed_count} (Resend sandbox only sends to your verified Resend email unless a domain is verified)`,
          "error"
        );
      } else {
        toast(`Sent ${res.sent_count} email(s)`);
      }
    },
    onError: (err) =>
      toast(err instanceof Error ? err.message : "Send failed", "error"),
  });

  const emails = emailsQuery.data || [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Review personalised follow-up drafts before sending.
        </p>
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => generateMutation.mutate()}
            disabled={generateMutation.isPending}
          >
            <Mail className="mr-1.5 h-4 w-4" />
            Generate Drafts
          </Button>
          <Button
            size="sm"
            onClick={() => sendMutation.mutate(undefined)}
            disabled={
              sendMutation.isPending || emails.every((e) => e.status === "sent")
            }
          >
            <Send className="mr-1.5 h-4 w-4" />
            Send All Drafts
          </Button>
        </div>
      </div>

      {emails.length === 0 ? (
        <Card>
          <CardContent className="py-8 text-center text-sm text-muted-foreground">
            No follow-up drafts yet. Participants need email addresses to
            receive follow-ups.
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {emails.map((email) => (
            <Card key={email.id}>
              <CardHeader className="flex flex-row items-center justify-between gap-2 pb-2">
                <div className="space-y-1">
                  <CardTitle className="text-sm">{email.to_email}</CardTitle>
                  {editingId === email.id ? (
                    <div className="flex flex-wrap gap-2">
                      <Input
                        type="email"
                        placeholder="Recipient email"
                        value={toEmailDraft}
                        onChange={(e) => setToEmailDraft(e.target.value)}
                        className="w-60"
                      />
                      <Input
                        placeholder="Subject"
                        value={subjectDraft}
                        onChange={(e) => setSubjectDraft(e.target.value)}
                        className="w-72"
                      />
                      <Button
                        size="sm"
                        onClick={() =>
                          updateMutation.mutate({
                            id: email.id,
                            to_email: toEmailDraft,
                            subject: subjectDraft,
                          })
                        }
                      >
                        Save
                      </Button>
                    </div>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {email.subject}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <Badge
                    variant={
                      email.status === "sent"
                        ? "success"
                        : email.status === "failed"
                          ? "destructive"
                          : "secondary"
                    }
                  >
                    {email.status}
                  </Badge>
                  {email.status !== "sent" && (
                    <>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setEditingId(email.id);
                          setToEmailDraft(email.to_email);
                          setSubjectDraft(email.subject);
                        }}
                      >
                        Edit
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => sendMutation.mutate([email.id])}
                        disabled={sendMutation.isPending}
                      >
                        Send
                      </Button>
                    </>
                  )}
                </div>
              </CardHeader>
              <CardContent>
                <div
                  className="max-h-52 overflow-auto rounded border bg-white p-3 text-xs text-slate-900"
                  dangerouslySetInnerHTML={{ __html: email.body_html }}
                />
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
