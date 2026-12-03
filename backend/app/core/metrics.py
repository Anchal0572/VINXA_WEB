from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS_TOTAL = Counter(
    "vinxa_http_requests_total",
    "Total HTTP requests handled by VINXA API",
    ["method", "path", "status"],
)

WEBHOOK_EVENTS_TOTAL = Counter(
    "vinxa_webhook_events_total",
    "Total incoming webhook events",
    ["provider", "event_type", "status"],
)

QUEUE_DEPTH = Gauge(
    "vinxa_queue_depth",
    "Current number of queued or running background jobs",
)

JOB_DURATION_SECONDS = Histogram(
    "vinxa_job_duration_seconds",
    "Background worker job execution duration in seconds",
    ["job_name", "status"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0, 60.0, 120.0),
)

LLM_REQUESTS_TOTAL = Counter(
    "vinxa_llm_requests_total",
    "Total LLM API calls",
    ["provider", "model", "status"],
)

LLM_TOKENS_TOTAL = Counter(
    "vinxa_llm_tokens_total",
    "Total LLM tokens consumed",
    ["provider", "model", "kind"],
)

LLM_LATENCY_SECONDS = Histogram(
    "vinxa_llm_latency_seconds",
    "LLM API call latency in seconds",
    ["provider", "model"],
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0, 60.0, 90.0),
)


def render_prometheus_metrics() -> tuple[bytes, str]:
    """Serialize Prometheus metrics payload and content type."""
    return generate_latest(), CONTENT_TYPE_LATEST
