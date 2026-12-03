# VINXA Benchmark Report
Generated: 2026-12-02T20:03:22.936116+00:00

## 1. Diarization & Overlap Detection
| Strategy | Segment Acc | Word Acc | DER Error | Overlap F1 |
|---|---:|---:|---:|---:|
| mixed_stream_only | 0.0% | 0.0% | 100.0% | 100.0% |
| active_speaker_only | 50.0% | 52.2% | 47.8% | 0.0% |
| perfect_stream_only | 75.0% | 73.9% | 26.1% | 100.0% |
| vinxa_hybrid | 100.0% | 100.0% | 0.0% | 100.0% |

## 2. Retrieval & RAG Grounding
- Total questions: **32** (27 answerable, 5 unanswerable)
- Citation accuracy: **100.0%**
- Answer faithfulness: **100.0%**
- Not-found correctness: **100.0%**

| Retrieval Mode | Recall@5 | MRR |
|---|---:|---:|
| vector_only | 40.7% | 21.1% |
| keyword_only | 100.0% | 98.2% |
| hybrid_rrf | 100.0% | 78.6% |
| hybrid_rerank | 100.0% | 96.3% |
| summary_first_hybrid | 96.3% | 92.0% |

## 3. Latency & Cost
- 1-hour meeting ingestion (p50 / p95): **3.88 ms / 6.35 ms**
- Retrieval latency (p50 / p95): **38.14 ms / 60.64 ms**
- Answer TTFT (p50 / p95): **0.38 ms / 0.43 ms**
- Avg tokens per question: **283.6**
