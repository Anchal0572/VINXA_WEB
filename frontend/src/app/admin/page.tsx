"use client";

import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw, RotateCcw } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, type JobRunRead, type JobsPageResponse } from "@/lib/api/client";

const STATUS_BADGE_VARIANT: Record<
  string,
  "default" | "secondary" | "destructive" | "outline"
> = {
  succeeded: "default",
  running: "secondary",
  queued: "outline",
  failed: "destructive",
  dead_letter: "destructive",
};

export default function AdminJobsPage() {
  const [data, setData] = useState<JobsPageResponse | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadJobs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listAdminJobs(statusFilter || undefined);
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load jobs");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadJobs();
  }, [loadJobs]);

  const handleRetry = async (job: JobRunRead) => {
    setRetryingId(job.id);
    setError(null);
    try {
      await api.retryAdminJob(job.id);
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to retry job");
    } finally {
      setRetryingId(null);
    }
  };

  const counts = data?.counts_by_status || {};

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">
              Admin Job Queue
            </h1>
            <p className="text-sm text-muted-foreground">
              Monitor background worker runs, dead-letter queue items, and retry
              failed jobs.
            </p>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadJobs()}
            disabled={loading}
          >
            <RefreshCw className="mr-2 h-4 w-4" />
            Refresh
          </Button>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {["queued", "running", "succeeded", "failed", "dead_letter"].map(
            (key) => (
              <Card
                key={key}
                className="cursor-pointer transition-colors hover:border-primary"
                onClick={() =>
                  setStatusFilter((prev) => (prev === key ? "" : key))
                }
              >
                <CardHeader className="pb-2">
                  <CardTitle className="text-xs font-medium uppercase text-muted-foreground">
                    {key.replace("_", " ")}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold">{counts[key] ?? 0}</div>
                </CardContent>
              </Card>
            )
          )}
        </div>

        {error && (
          <div className="rounded-md border border-destructive/50 bg-destructive/10 px-4 py-2 text-sm text-destructive">
            {error}
          </div>
        )}

        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="text-base">
              Job Runs {statusFilter ? `(${statusFilter})` : ""}
            </CardTitle>
            {statusFilter && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setStatusFilter("")}
              >
                Clear filter
              </Button>
            )}
          </CardHeader>
          <CardContent>
            {loading && !data ? (
              <p className="text-sm text-muted-foreground">Loading jobs...</p>
            ) : !data || data.items.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No background jobs recorded yet.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b text-xs uppercase text-muted-foreground">
                      <th className="py-2 pr-4">Job</th>
                      <th className="py-2 pr-4">Status</th>
                      <th className="py-2 pr-4">Attempts</th>
                      <th className="py-2 pr-4">Error</th>
                      <th className="py-2 pr-4">Created</th>
                      <th className="py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((job) => (
                      <tr key={job.id} className="border-b last:border-0">
                        <td className="py-2.5 pr-4 font-medium">
                          <div>{job.job_name}</div>
                          <div className="text-xs text-muted-foreground">
                            {job.idempotency_key}
                          </div>
                        </td>
                        <td className="py-2.5 pr-4">
                          <Badge
                            variant={
                              STATUS_BADGE_VARIANT[job.status] || "outline"
                            }
                          >
                            {job.status}
                          </Badge>
                        </td>
                        <td className="py-2.5 pr-4">
                          {job.attempts}/{job.max_attempts}
                        </td>
                        <td className="max-w-xs truncate py-2.5 pr-4 text-xs text-muted-foreground">
                          {job.last_error || "—"}
                        </td>
                        <td className="py-2.5 pr-4 text-xs text-muted-foreground">
                          {new Date(job.created_at).toLocaleString()}
                        </td>
                        <td className="py-2.5 text-right">
                          {(job.status === "failed" ||
                            job.status === "dead_letter") && (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={retryingId === job.id}
                              onClick={() => void handleRetry(job)}
                            >
                              <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
                              {retryingId === job.id ? "Retrying..." : "Retry"}
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppShell>
  );
}
