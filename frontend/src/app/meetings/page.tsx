"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { PlatformPill, StatusBadge } from "@/components/meeting-helpers";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api/client";

export default function MeetingsListPage() {
  const [search, setSearch] = useState("");
  const [platformFilter, setPlatformFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");

  const meetingsQuery = useQuery({
    queryKey: ["meetings"],
    queryFn: api.listMeetings,
    refetchInterval: (q) => {
      const list = q.state.data || [];
      return list.some((m) =>
        ["joining", "in_call", "processing"].includes(m.status)
      )
        ? 2500
        : false;
    },
  });

  const filtered = useMemo(() => {
    const items = meetingsQuery.data || [];
    return items.filter((m) => {
      if (platformFilter !== "all" && m.platform !== platformFilter)
        return false;
      if (statusFilter !== "all" && m.status !== statusFilter) return false;
      if (search.trim()) {
        const q = search.toLowerCase();
        if (
          !m.title.toLowerCase().includes(q) &&
          !m.meeting_url.toLowerCase().includes(q)
        ) {
          return false;
        }
      }
      return true;
    });
  }, [meetingsQuery.data, platformFilter, statusFilter, search]);

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Meetings</h1>
          <p className="text-sm text-muted-foreground">
            Browse, filter, and inspect speaker-diarized meeting recordings.
          </p>
        </div>

        <div className="flex flex-wrap gap-3">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
            <Input
              aria-label="Search meetings"
              className="pl-9"
              placeholder="Search by title or URL..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            aria-label="Filter by platform"
            className="h-10 rounded-md border border-input bg-background px-3 text-sm"
            value={platformFilter}
            onChange={(e) => setPlatformFilter(e.target.value)}
          >
            <option value="all">All Platforms</option>
            <option value="meet">Google Meet</option>
            <option value="zoom">Zoom</option>
            <option value="teams">MS Teams</option>
          </select>
          <select
            aria-label="Filter by status"
            className="h-10 rounded-md border border-input bg-background px-3 text-sm"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">All Statuses</option>
            <option value="scheduled">Scheduled</option>
            <option value="joining">Joining</option>
            <option value="in_call">In Call</option>
            <option value="processing">Processing</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
          </select>
        </div>

        {meetingsQuery.isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </div>
        ) : filtered.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-muted-foreground">
              No matching meetings found.
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-3">
            {filtered.map((m) => (
              <Link key={m.id} href={`/meetings/${m.id}`} className="block">
                <Card className="transition-colors hover:border-primary/50">
                  <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
                    <div className="space-y-1">
                      <div className="font-semibold">{m.title}</div>
                      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                        <PlatformPill platform={m.platform} />
                        <span>{new Date(m.created_at).toLocaleString()}</span>
                        {m.duration_sec != null && (
                          <span>
                            · {Math.max(1, Math.round(m.duration_sec / 60))} min
                          </span>
                        )}
                      </div>
                    </div>
                    <StatusBadge status={m.status} />
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </div>
    </AppShell>
  );
}
