# Phase 2 release checklist

This checklist covers local release evidence for text generation, read-only tools, workflows, checkpoints and demo mode. Deployment and live-model quality need separate evidence.

| Check | Evidence |
|---|---|
| Scripted generation, tool selection, arguments, ordering, dependencies, repeats, partial failures and truncation | `uv run --locked python -m app.evaluation --json` and `tests/test_evaluation.py` |
| Limits, cancellation, state isolation, retry classification, tracing and untrusted content | `tests/test_llm.py`, `tests/test_tool_runner.py`, `tests/test_gemini.py` |
| Authentication, ownership, exact Origin, CSRF, state/version and expiry | `tests/integration/test_runs.py` and `tests/integration/test_phase2_review.py` |
| Checkpoint integrity, context, wrong keys, nonce sample and bounded storage | `tests/test_demo_checkpoint.py` and `tests/test_evaluation.py` |
| Real process kill and fresh-process recovery, stale writes, retention races, connection release | `tests/integration/test_phase2_review.py` on the isolated PostgreSQL project |
| Migration upgrade, downgrade, re-upgrade, preservation and drift | `tests/integration/test_migrations.py` |
| Demo startup and no Gemini initialization | `uv run --locked python -m app.demo_smoke` and `tests/test_demo_checkpoint.py` |
| Local synthetic concurrency and recovery after load | `uv run --locked python -m app.evaluation --benchmark --json` |
| Existing frontend and OpenAPI regression | CI-equivalent frontend commands and comparison with the previous revision |
| Live Gemini quality | Run `uv run --locked python -m app.evaluation --live --json` explicitly and retain the sample with provider model and date recorded separately |

## Findings and deployment follow-up

- **Medium, fixed.** A rate-limited resume could start the persisted deadline before the request was admitted. A caller could receive a `Retry-After` longer than the remaining run lifetime. Admission now precedes the claim. A PostgreSQL regression asserts the rejected run still has an unset deadline and can start from a fresh worker.
- **Limitations.** A successful workflow only confirms completion of the accepted calls. An interrupted node remains uncertain; the application refuses automatic replay. Recovery needs a compatible state version, mode and encryption key. Changing the key renders existing ciphertext unreadable. The nonce test samples fresh nonces and checks the code's random 96-bit construction. It cannot establish uniqueness across deployments or over the lifetime of a key. [AES-GCM API](https://cryptography.io/en/stable/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESGCM)
- **Deployment checks.** Set and protect the shared key, plan expiry and rotation, schedule bounded cleanup, apply migrations, and validate backup retention. Load-test the actual worker and database configuration before setting capacity targets. Rate and concurrency limits are process-local. The synthetic benchmark cannot predict live Gemini latency, quota behavior, cross-worker capacity or cache performance.

## Benchmark method

The benchmark uses one service with four concurrency slots and a 13-request process window. It sends three batches of eight concurrent requests to a demo provider with a fixed 20 ms artificial wait. A follow-up probe must succeed after the burst, and one more request exercises the rate limit. Latency percentiles are nearest-rank over successful requests, and throughput is successful requests divided by total wall time. Results include provider peak activity and activity after completion. Timings vary with host scheduling.

## Recorded local sample

The scripted suite passed 12 of 12 cases across 19 inference attempts and 11 executed or failed tool calls. The provider fixtures reported 42 input and 12 output tokens in total, and 13 attempts did not report usage. The benchmark recorded 13 successes, 12 busy rejections and one rate-limit rejection. It completed in 84.813 ms at 153.28 successful requests per second. Accepted latency was 22.165 ms at p50 and 31.577 ms at p95 and p99. Peak active requests reached four, the follow-up probe passed and final active requests were zero.

The Phase 2.7 live Gemini sample and deployed load verification remain pending.
