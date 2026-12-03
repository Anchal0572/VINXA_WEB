"use client";

import React from "react";
import { useQuery } from "@tanstack/react-query";
import { AppShell } from "@/components/app-shell";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { API_BASE_URL } from "@/lib/api/client";

interface DiarizationRow {
  strategy: string;
  segment_accuracy: number;
  word_accuracy: number;
  der_error: number;
  overlap_precision: number;
  overlap_recall: number;
  overlap_f1: number;
}

interface AblationRow {
  mode: string;
  recall_at_5: number;
  mrr: number;
}

interface BenchmarkPayload {
  generated_at: string;
  diarization: DiarizationRow[];
  retrieval: {
    total_questions: number;
    answerable_count: number;
    unanswerable_count: number;
    citation_accuracy: number;
    answer_faithfulness: number;
    not_found_correctness: number;
    ablations: AblationRow[];
  };
  latency: {
    ingest_1hr_p50_ms: number;
    ingest_1hr_p95_ms: number;
    retrieval_p50_ms: number;
    retrieval_p95_ms: number;
    ttft_p50_ms: number;
    ttft_p95_ms: number;
    avg_tokens_per_question: number;
  };
}

export default function BenchmarkPage() {
  const query = useQuery<BenchmarkPayload>({
    queryKey: ["benchmark"],
    queryFn: async () => {
      const res = await fetch(`${API_BASE_URL}/api/benchmark`);
      if (!res.ok) throw new Error("Benchmark report not generated yet.");
      return (await res.json()) as BenchmarkPayload;
    },
  });

  const data = query.data;

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            Evaluation Benchmark
          </h1>
          <p className="text-sm text-muted-foreground">
            Measured diarization accuracy, overlap F1, retrieval ablations, and
            latency metrics.
          </p>
        </div>

        {query.isLoading ? (
          <div className="space-y-4">
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : query.isError || !data ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-muted-foreground">
              Benchmark report not generated yet. Run{" "}
              <code className="rounded bg-muted px-1.5 py-0.5">
                python -m eval.run --all
              </code>{" "}
              in{" "}
              <code className="rounded bg-muted px-1.5 py-0.5">/backend</code>.
            </CardContent>
          </Card>
        ) : (
          <>
            {/* Top Summary Cards */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-xs text-muted-foreground">
                    Citation Accuracy
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold">
                    {(data.retrieval.citation_accuracy * 100).toFixed(1)}%
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Across {data.retrieval.answerable_count} Q&amp;A pairs
                  </p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-xs text-muted-foreground">
                    Answer Faithfulness
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold">
                    {(data.retrieval.answer_faithfulness * 100).toFixed(1)}%
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Grounded in cited chunks
                  </p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-xs text-muted-foreground">
                    Not-Found Correctness
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold">
                    {(data.retrieval.not_found_correctness * 100).toFixed(1)}%
                  </div>
                  <p className="text-xs text-muted-foreground">
                    On {data.retrieval.unanswerable_count} unanswerable
                    questions
                  </p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-xs text-muted-foreground">
                    Retrieval Latency (p50 / p95)
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold">
                    {data.latency.retrieval_p50_ms} /{" "}
                    {data.latency.retrieval_p95_ms} ms
                  </div>
                  <p className="text-xs text-muted-foreground">
                    1h ingestion p50: {data.latency.ingest_1hr_p50_ms} ms ·{" "}
                    {data.latency.avg_tokens_per_question} tok/Q
                  </p>
                </CardContent>
              </Card>
            </div>

            {/* Diarization Comparison */}
            <Card>
              <CardHeader>
                <CardTitle>
                  Diarization &amp; Overlap Strategy Comparison
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-5">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="border-b bg-muted/50 text-left">
                      <tr>
                        <th className="p-2.5">Strategy</th>
                        <th className="p-2.5 text-right">Segment Acc</th>
                        <th className="p-2.5 text-right">Word Acc</th>
                        <th className="p-2.5 text-right">DER Error</th>
                        <th className="p-2.5 text-right">Overlap F1</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {data.diarization.map((row) => (
                        <tr key={row.strategy}>
                          <td className="p-2.5 font-medium">{row.strategy}</td>
                          <td className="p-2.5 text-right">
                            {(row.segment_accuracy * 100).toFixed(1)}%
                          </td>
                          <td className="p-2.5 text-right">
                            {(row.word_accuracy * 100).toFixed(1)}%
                          </td>
                          <td className="p-2.5 text-right">
                            {(row.der_error * 100).toFixed(1)}%
                          </td>
                          <td className="p-2.5 text-right">
                            {(row.overlap_f1 * 100).toFixed(1)}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="space-y-2">
                  {data.diarization.map((row) => (
                    <div key={row.strategy} className="space-y-1 text-xs">
                      <div className="flex justify-between">
                        <span className="font-medium">{row.strategy}</span>
                        <span>
                          Word Acc: {(row.word_accuracy * 100).toFixed(1)}%
                        </span>
                      </div>
                      <div className="h-3 w-full rounded bg-muted overflow-hidden">
                        <div
                          className="h-full rounded bg-blue-600"
                          style={{
                            width: `${Math.round(row.word_accuracy * 100)}%`,
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>

            {/* Retrieval Ablations */}
            <Card>
              <CardHeader>
                <CardTitle>Retrieval Ablations (Recall@5 &amp; MRR)</CardTitle>
              </CardHeader>
              <CardContent className="space-y-5">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="border-b bg-muted/50 text-left">
                      <tr>
                        <th className="p-2.5">Mode</th>
                        <th className="p-2.5 text-right">Recall@5</th>
                        <th className="p-2.5 text-right">MRR</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {data.retrieval.ablations.map((row) => (
                        <tr key={row.mode}>
                          <td className="p-2.5 font-medium">{row.mode}</td>
                          <td className="p-2.5 text-right">
                            {(row.recall_at_5 * 100).toFixed(1)}%
                          </td>
                          <td className="p-2.5 text-right">
                            {(row.mrr * 100).toFixed(1)}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="space-y-2">
                  {data.retrieval.ablations.map((row) => (
                    <div key={row.mode} className="space-y-1 text-xs">
                      <div className="flex justify-between">
                        <span className="font-medium">{row.mode}</span>
                        <span>
                          R@5: {(row.recall_at_5 * 100).toFixed(1)}% · MRR:{" "}
                          {(row.mrr * 100).toFixed(1)}%
                        </span>
                      </div>
                      <div className="h-3 w-full rounded bg-muted overflow-hidden">
                        <div
                          className="h-full rounded bg-emerald-600"
                          style={{
                            width: `${Math.round(row.recall_at_5 * 100)}%`,
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          </>
        )}
      </div>
    </AppShell>
  );
}
