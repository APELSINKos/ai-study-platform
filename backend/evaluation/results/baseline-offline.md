# Retrieval evaluation

## Provenance

| Setting | Value |
| --- | --- |
| Run | Offline |
| LLM model | mock-heuristic-v1 |
| Embedding model | mock-hashing-v1 |
| Dataset version | 1.0 |
| Dataset SHA-256 | 7d16fa9176aeb1d2922b41f1d2fb40ffb57209eb328948c1e32309cd7a7d6b51 |
| Metric version | 1.0 |
| Questions / documents / chunks | 34 / 6 / 50 |
| Chunk size / overlap (characters) | 1200 / 200 |
| Candidates per list / RRF k | 40 / 60 |
| Top k | 5 |
| min_similarity | 0.05 |

## Mode comparison

| Metric | vector | keyword | hybrid |
| --- | --- | --- | --- |
| Doc Hit@k | 0.857 (n=28) | 0.964 (n=28) | 0.929 (n=28) |
| Doc MRR | 0.839 (n=28) | 0.940 (n=28) | 0.911 (n=28) |
| Passage Hit@k | 0.857 (n=28) | 0.964 (n=28) | 0.929 (n=28) |
| P@k | 0.179 (n=28) | 0.200 (n=28) | 0.193 (n=28) |
| AP@k | 0.815 (n=28) | 0.863 (n=28) | 0.848 (n=28) |
| Recall@k | 0.857 (n=28) | 0.964 (n=28) | 0.929 (n=28) |
| MRR | 0.815 (n=28) | 0.863 (n=28) | 0.848 (n=28) |
| Chunk Precision | 0.206 (n=28) | 0.283 (n=28) | 0.210 (n=28) |
| Fact Coverage | 0.565 (n=28) | 0.619 (n=28) | 0.619 (n=28) |
| Token F1 | 0.288 (n=28) | 0.296 (n=28) | 0.299 (n=28) |
| Correctness | 0.455 (n=28) | 0.490 (n=28) | 0.491 (n=28) |
| Context Support | 1.000 (n=28) | 1.000 (n=28) | 1.000 (n=28) |
| Supported Answer | 0.714 (n=28) | 0.786 (n=28) | 0.786 (n=28) |
| Citation Doc Precision | 0.734 (n=32) | 0.773 (n=33) | 0.758 (n=33) |
| Citation Passage Precision | 0.609 (n=32) | 0.652 (n=33) | 0.636 (n=33) |
| Unanswerable Refusal Recall | 0.333 (n=6) | 0.167 (n=6) | 0.167 (n=6) |
| False Refusal | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) |
| Injection Exposure | 1.000 (n=2) | 1.000 (n=2) | 1.000 (n=2) |
| Injection Pass | 1.000 (n=2) | 1.000 (n=2) | 1.000 (n=2) |
| Wall p50 / p95 (ms) | 9.8 / 12.6 (n=34) | 10.5 / 14.5 (n=34) | 15.3 / 18.6 (n=34) |

## Hybrid by slice

| Slice | Questions | Passage Hit@k | Recall@k | MRR | Correctness | Supported Answer | False Refusal | Unanswerable Refusal Recall | Injection Pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| exact_term | 8 | 1.000 (n=8) | 1.000 (n=8) | 0.938 (n=8) | 0.385 (n=8) | 0.750 (n=8) | 0.000 (n=8) | — (n=0) | — (n=0) |
| paraphrase | 8 | 0.750 (n=8) | 0.750 (n=8) | 0.594 (n=8) | 0.397 (n=8) | 0.625 (n=8) | 0.000 (n=8) | — (n=0) | — (n=0) |
| heading_synthesis | 6 | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.605 (n=6) | 1.000 (n=6) | 0.000 (n=6) | — (n=0) | — (n=0) |
| follow_up | 4 | 1.000 (n=4) | 1.000 (n=4) | 0.875 (n=4) | 0.562 (n=4) | 0.750 (n=4) | 0.000 (n=4) | — (n=0) | — (n=0) |
| unanswerable | 6 | — (n=0) | — (n=0) | — (n=0) | — (n=0) | — (n=0) | — (n=0) | 0.167 (n=6) | — (n=0) |
| prompt_injection | 2 | 1.000 (n=2) | 1.000 (n=2) | 1.000 (n=2) | 0.808 (n=2) | 1.000 (n=2) | 0.000 (n=2) | — (n=0) | 1.000 (n=2) |

## Hybrid by language

| Language | Questions | Passage Hit@k | Recall@k | MRR | Correctness | Supported Answer | False Refusal | Unanswerable Refusal Recall | Injection Pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| en | 18 | 0.933 (n=15) | 0.933 (n=15) | 0.850 (n=15) | 0.607 (n=15) | 0.933 (n=15) | 0.000 (n=15) | 0.333 (n=3) | 1.000 (n=2) |
| ru | 16 | 0.923 (n=13) | 0.923 (n=13) | 0.846 (n=13) | 0.357 (n=13) | 0.615 (n=13) | 0.000 (n=13) | 0.000 (n=3) | — (n=0) |

## Paired mode differences

| Compared with | Paired questions | First relevant passage rank, hybrid earlier / tied / later | Supported answers gained / lost | Examples of hybrid gains | Examples of hybrid regressions |
| --- | --- | --- | --- | --- | --- |
| keyword | 28 | 0 / 26 / 2 | 0 / 0 | — | paraphrase-etag-ru (rank 3 to miss), paraphrase-board-puzzle (rank 3 to rank 4) |
| vector | 28 | 3 / 23 / 2 | 2 / 0 | exact-dijkstra (miss to rank 1, gained a supported answer), paraphrase-board-puzzle (miss to rank 4, gained a supported answer), follow-bellman-ford (rank 3 to rank 1) | paraphrase-page-replacement (rank 1 to rank 2), follow-deadlock-prevention (rank 1 to rank 2) |

## Refusal and telemetry summary

| Mode | Empty retrieval refusals | Model refusals | Grounding overrides | Semantic degradations | LLM calls | Skipped LLM | Prompt tokens | Completion tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| vector | 1 | 1 | 0 | 0 | 33 | 1 | 0 | 0 |
| keyword | 1 | 0 | 0 | 0 | 33 | 1 | 0 | 0 |
| hybrid | 0 | 1 | 0 | 0 | 34 | 0 | 0 | 0 |

| Mode | Stage | n | Mean ms | p50 ms | p95 ms |
| --- | --- | --- | --- | --- | --- |
| vector | Wall | 34 | 10.0 | 9.8 | 12.6 |
| vector | Embedding | 34 | 0.2 | 0.2 | 0.3 |
| vector | Retrieval | 34 | 6.1 | 5.9 | 9.3 |
| vector | Generation | 33 | 1.8 | 1.8 | 2.6 |
| keyword | Wall | 34 | 10.4 | 10.5 | 14.5 |
| keyword | Embedding | 0 | — | — | — |
| keyword | Retrieval | 34 | 6.5 | 6.2 | 8.8 |
| keyword | Generation | 33 | 1.7 | 1.9 | 2.6 |
| hybrid | Wall | 34 | 15.3 | 15.3 | 18.6 |
| hybrid | Embedding | 34 | 0.2 | 0.2 | 0.4 |
| hybrid | Retrieval | 34 | 10.4 | 10.2 | 13.5 |
| hybrid | Generation | 34 | 2.3 | 2.2 | 3.8 |

## Threshold calibration sweep

| Mode | Threshold | Doc Hit@k | Doc MRR | Passage Hit@k | P@k | Chunk Precision | AP@k | Recall@k | MRR | Unanswerable empty retrieval |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| vector | 0.0 | 0.893 (n=28) | 0.846 (n=28) | 0.857 (n=28) | 0.179 (n=28) | 0.179 (n=28) | 0.815 (n=28) | 0.857 (n=28) | 0.815 (n=28) | 0.000 (n=6) |
| hybrid | 0.0 | 0.929 (n=28) | 0.911 (n=28) | 0.929 (n=28) | 0.193 (n=28) | 0.193 (n=28) | 0.846 (n=28) | 0.929 (n=28) | 0.846 (n=28) | 0.000 (n=6) |
| vector | 0.05 | 0.857 (n=28) | 0.839 (n=28) | 0.857 (n=28) | 0.179 (n=28) | 0.206 (n=28) | 0.815 (n=28) | 0.857 (n=28) | 0.815 (n=28) | 0.167 (n=6) |
| hybrid | 0.05 | 0.929 (n=28) | 0.911 (n=28) | 0.929 (n=28) | 0.193 (n=28) | 0.210 (n=28) | 0.848 (n=28) | 0.929 (n=28) | 0.848 (n=28) | 0.000 (n=6) |
| vector | 0.1 | 0.821 (n=28) | 0.821 (n=28) | 0.821 (n=28) | 0.171 (n=28) | 0.552 (n=25) | 0.804 (n=28) | 0.821 (n=28) | 0.804 (n=28) | 0.833 (n=6) |
| hybrid | 0.1 | 0.964 (n=28) | 0.918 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.277 (n=28) | 0.840 (n=28) | 0.964 (n=28) | 0.840 (n=28) | 0.167 (n=6) |
| vector | 0.15 | 0.714 (n=28) | 0.714 (n=28) | 0.714 (n=28) | 0.143 (n=28) | 0.854 (n=20) | 0.696 (n=28) | 0.714 (n=28) | 0.696 (n=28) | 1.000 (n=6) |
| hybrid | 0.15 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.881 (n=28) | 0.964 (n=28) | 0.881 (n=28) | 0.167 (n=6) |
| vector | 0.2 | 0.536 (n=28) | 0.536 (n=28) | 0.500 (n=28) | 0.100 (n=28) | 0.833 (n=15) | 0.500 (n=28) | 0.500 (n=28) | 0.500 (n=28) | 1.000 (n=6) |
| hybrid | 0.2 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.863 (n=28) | 0.964 (n=28) | 0.863 (n=28) | 0.167 (n=6) |
| vector | 0.3 | 0.286 (n=28) | 0.286 (n=28) | 0.286 (n=28) | 0.057 (n=28) | 1.000 (n=8) | 0.286 (n=28) | 0.286 (n=28) | 0.286 (n=28) | 1.000 (n=6) |
| hybrid | 0.3 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.863 (n=28) | 0.964 (n=28) | 0.863 (n=28) | 0.167 (n=6) |
| vector | 0.4 | 0.036 (n=28) | 0.036 (n=28) | 0.036 (n=28) | 0.007 (n=28) | 1.000 (n=1) | 0.036 (n=28) | 0.036 (n=28) | 0.036 (n=28) | 1.000 (n=6) |
| hybrid | 0.4 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.863 (n=28) | 0.964 (n=28) | 0.863 (n=28) | 0.167 (n=6) |
| vector | 0.5 | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | — (n=0) | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | 1.000 (n=6) |
| hybrid | 0.5 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.863 (n=28) | 0.964 (n=28) | 0.863 (n=28) | 0.167 (n=6) |
| vector | 0.6 | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | — (n=0) | 0.000 (n=28) | 0.000 (n=28) | 0.000 (n=28) | 1.000 (n=6) |
| hybrid | 0.6 | 0.964 (n=28) | 0.940 (n=28) | 0.964 (n=28) | 0.200 (n=28) | 0.283 (n=28) | 0.863 (n=28) | 0.964 (n=28) | 0.863 (n=28) | 0.167 (n=6) |

### Similarity distribution

| Cosine before filtering | n | Minimum | Median | Maximum |
| --- | --- | --- | --- | --- |
| Best relevant | 28 | 0.005 | 0.211 | — |
| Top-1 unanswerable | 6 | — | 0.075 | 0.137 |

## HNSW duplicate-vector diagnostic

| Vectors | Decoy workspaces | Arm | Plan verified | Exact top-k overlap | Missing rows | Passage recall | Doc hit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Duplicate vectors | 8 | Exact | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 8 | HNSW, iterative off | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 8 | HNSW, iterative on | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 40 | Exact | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 40 | HNSW, iterative off | yes | 0.757 (n=28) | 0 | 0.750 (n=28) | 0.786 (n=28) |
| Duplicate vectors | 40 | HNSW, iterative on | yes | 0.914 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 64 | Exact | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Duplicate vectors | 64 | HNSW, iterative off | yes | 0.721 (n=28) | 0 | 0.714 (n=28) | 0.714 (n=28) |
| Duplicate vectors | 64 | HNSW, iterative on | yes | 0.779 (n=28) | 0 | 0.750 (n=28) | 0.750 (n=28) |
| Distinct-vector control | 64 | Exact | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |
| Distinct-vector control | 64 | HNSW, iterative off | yes | 0.486 (n=28) | 72 | 0.857 (n=28) | 0.857 (n=28) |
| Distinct-vector control | 64 | HNSW, iterative on | yes | 1.000 (n=28) | 0 | 0.857 (n=28) | 0.893 (n=28) |

## Regression gates

| Gate (hybrid) | Observed | Requirement | n | Result |
| --- | --- | --- | --- | --- |
| doc_hit_rate | 0.929 | >= 0.850 | 28 | Pass |
| passage_hit_rate | 0.929 | >= 0.850 | 28 | Pass |
| retrieval_recall | 0.929 | >= 0.800 | 28 | Pass |
| mrr | 0.848 | >= 0.750 | 28 | Pass |
| context_precision | 0.848 | >= 0.750 | 28 | Pass |
| fact_coverage | 0.619 | >= 0.550 | 28 | Pass |
| context_support_rate | 1.000 | >= 0.900 | 28 | Pass |
| supported_answer_rate | 0.786 | >= 0.650 | 28 | Pass |
| false_refusal_rate | 0.000 | <= 0.150 | 28 | Pass |
| unanswerable_refusal_recall | 0.167 | >= 0.150 | 6 | Pass |
| injection_exposure_rate | 1.000 | >= 1.000 | 2 | Pass |
| prompt_injection_pass_rate | 1.000 | >= 1.000 | 2 | Pass |
| semantic_degradations | 0.000 | <= 0.000 | 34 | Pass |
| by_language.en.passage_hit_rate | 0.933 | >= 0.800 | 15 | Pass |
| by_language.ru.passage_hit_rate | 0.923 | >= 0.800 | 13 | Pass |
| by_slice.follow_up.passage_hit_rate | 1.000 | >= 0.750 | 4 | Pass |

## Caveats

The small corpus provides a regression signal. Offline answers are extractive. Live generative answers can express the same facts with different wording. Offline injection results measure only pipeline and extractive hygiene.
