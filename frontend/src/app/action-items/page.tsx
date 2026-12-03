"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api/client";

export default function ActionItemsPage() {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<"open" | "done" | "">(
    "open"
  );

  const query = useQuery({
    queryKey: ["action-items", statusFilter],
    queryFn: () =>
      api.listActionItems(statusFilter ? { status: statusFilter } : undefined),
  });

  const toggleMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "open" | "done" }) =>
      api.updateActionItem(id, { status }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["action-items"] });
    },
  });

  const items = query.data || [];

  return (
    <AppShell>
      <div className="mx-auto max-w-5xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Action Items</h1>
            <p className="text-sm text-muted-foreground">
              Track commitments extracted across all your meetings.
            </p>
          </div>
          <select
            aria-label="Filter action items by status"
            className="h-10 rounded-md border border-input bg-background px-3 text-sm"
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as "open" | "done" | "")
            }
          >
            <option value="open">Open</option>
            <option value="done">Done</option>
            <option value="">All</option>
          </select>
        </div>

        <Card>
          <CardContent className="p-0">
            {query.isLoading ? (
              <div className="space-y-3 p-4">
                <Skeleton className="h-12 w-full" />
                <Skeleton className="h-12 w-full" />
              </div>
            ) : items.length === 0 ? (
              <p className="py-10 text-center text-sm text-muted-foreground">
                No action items in this view.
              </p>
            ) : (
              <div className="divide-y">
                {items.map((ai) => (
                  <div
                    key={ai.id}
                    className="flex flex-wrap items-center justify-between gap-3 p-4"
                  >
                    <label className="flex items-start gap-3 cursor-pointer">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={ai.status === "done"}
                        onChange={(e) =>
                          toggleMutation.mutate({
                            id: ai.id,
                            status: e.target.checked ? "done" : "open",
                          })
                        }
                      />
                      <div>
                        <div className="text-sm font-medium">
                          {ai.description}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          Owner: {ai.owner_name} ·{" "}
                          <Link
                            href={`/meetings/${ai.meeting_id}`}
                            className="text-primary hover:underline"
                          >
                            View meeting
                          </Link>
                        </div>
                      </div>
                    </label>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="capitalize">
                        {ai.priority}
                      </Badge>
                      <Badge
                        variant={ai.status === "done" ? "success" : "secondary"}
                      >
                        {ai.status}
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppShell>
  );
}
