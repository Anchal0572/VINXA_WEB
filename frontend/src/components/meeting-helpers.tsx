import { Badge } from "@/components/ui/badge";

export function detectPlatformFromUrl(
  url: string
): "meet" | "zoom" | "teams" | "other" | null {
  const lower = url.trim().toLowerCase();
  if (!lower) return null;
  if (lower.includes("meet.google.com")) return "meet";
  if (lower.includes("zoom.us")) return "zoom";
  if (lower.includes("teams.microsoft.com") || lower.includes("teams.live.com"))
    return "teams";
  if (lower.startsWith("http://") || lower.startsWith("https://"))
    return "other";
  return null;
}

export function PlatformPill({ platform }: { platform: string }) {
  const labels: Record<string, { label: string; color: string }> = {
    meet: {
      label: "Google Meet",
      color: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
    },
    zoom: {
      label: "Zoom",
      color: "bg-blue-500/15 text-blue-600 dark:text-blue-400",
    },
    teams: {
      label: "MS Teams",
      color: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400",
    },
    other: {
      label: "Video Call",
      color: "bg-slate-500/15 text-slate-600 dark:text-slate-300",
    },
  };
  const info = labels[platform] || labels.other;
  return (
    <span
      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ${info.color}`}
    >
      {info.label}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const variantMap: Record<
    string,
    "default" | "secondary" | "success" | "warning" | "destructive"
  > = {
    scheduled: "secondary",
    joining: "warning",
    in_call: "default",
    processing: "warning",
    completed: "success",
    failed: "destructive",
  };
  const labelMap: Record<string, string> = {
    scheduled: "Scheduled",
    joining: "Joining",
    in_call: "In Call",
    processing: "Processing",
    completed: "Completed",
    failed: "Failed",
  };
  return (
    <Badge variant={variantMap[status] || "secondary"}>
      {labelMap[status] || status}
    </Badge>
  );
}

export function formatMs(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const mm = Math.floor(totalSec / 60);
  const ss = totalSec % 60;
  return `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}
