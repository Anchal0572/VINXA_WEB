"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { formatMs } from "@/components/meeting-helpers";
import { useToast } from "@/components/providers";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type CommitmentRead } from "@/lib/api/client";

type CommitmentTab = "open" | "overdue" | "done";

const STATUS_BADGE: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
  open: "secondary",
  overdue: "destructive",
  done: "default",
  unclear: "outline",
};

export default function CommitmentsPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [activeTab, setActiveTab] = useState<CommitmentTab>("open");

  const commitmentsQuery = useQuery({
    queryKey: ["commitments", activeTab],
    queryFn: () => api.listCommitments({ status: activeTab }),
  });

  const markDoneMutation = useMutation({
    mutationFn: (id: string) => api.markCommitmentStatus(id, "done"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["commitments"] });
      toast("Commitment marked as done");
    },
    onError: (err) => {
      toast(
        err instanceof Error ? err.message : "Failed to update commitment",
        "error"
      );
    },
  });

  const groupedByPerson = useMemo(() => {
    const groups = new Map<string, CommitmentRead[]>();
    for (const item of commitmentsQuery.data || []) {
      const key = item.owner_name || "Unassigned";
      const list = groups.get(key) || [];
      list.push(item);
      groups.set(key, list);
    }
    return Array.from(groups.entries());
  }, [commitmentsQuery.data]);

  return (
    <AppShell>
      <div className="mx-auto max-w-5xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            Commitment Tracker
          </h1>
          <p className="text-sm text-muted-foreground">
            Track promises made across all meetings and automatically verify follow-ups.
          </p>
        </div>

        <div className="flex gap-2 border-b pb-2" role="tablist">
          {(["open", "overdue", "done"] as CommitmentTab[]).map((tab) => (
            <Button
              key={tab}
              role="tab"
              aria-selected={activeTab === tab}
              variant={activeTab === tab ? "default" : "outline"}
              size="sm"
              onClick={() => setActiveTab(tab)}
            >
              {tab.charAt(0).toUpperCase() + tab.slice(1)}
            </Button>
          ))}
        </div>

        {commitmentsQuery.isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-28 w-full" />
          </div>
        ) : groupedByPerson.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-muted-foreground">
              No {activeTab} commitments found.
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-6">
            {groupedByPerson.map(([person, items]) => (
              <div key={person} className="space-y-3">
                <h2 className="text-lg font-semibold">{person}</h2>
                <div className="grid gap-3">
                  {items.map((c) => (
                    <Card key={c.id}>
                      <CardHeader className="flex flex-row items-start justify-between gap-3 pb-2">
                        <div className="space-y-1">
                          <CardTitle className="text-base">{c.text}</CardTitle>
                          <p className="text-xs italic text-muted-foreground">
                            &ldquo;{c.quote}&rdquo;
                          </p>
                        </div>
                        <Badge variant={STATUS_BADGE[c.status] || "outline"}>
                          {c.status}
                        </Badge>
                      </CardHeader>
                      <CardContent className="flex flex-wrap items-center justify-between gap-3 text-xs text-muted-foreground">
                        <div className="flex flex-wrap items-center gap-3">
                          <Link
                            href={`/meetings/${c.meeting_id}?t=${c.promised_at_ms}`}
                            className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
                          >
                            {c.meeting_title || "Source Meeting"} ·{" "}
                            {formatMs(c.promised_at_ms)}
                            <ExternalLink className="h-3 w-3" />
                          </Link>
                          {c.due_date && (
                            <span>Due: {c.due_date}</span>
                          )}
                          {c.resolved_in_meeting_id && (
                            <span>
                              Resolved in:{" "}
                              <Link
                                href={`/meetings/${c.resolved_in_meeting_id}`}
                                className="underline"
                              >
                                {c.resolved_meeting_title || "Follow-up meeting"}
                              </Link>
                            </span>
                          )}
                        </div>
                        {c.status !== "done" && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={markDoneMutation.isPending}
                            onClick={() => markDoneMutation.mutate(c.id)}
                          >
                            <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" />
                            Mark Done
                          </Button>
                        )}
                      </CardContent>
                    </Card>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </AppShell>
  );
}
