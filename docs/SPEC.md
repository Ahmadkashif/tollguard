<!-- P20 spec, copied verbatim from learning/reports/Voice AI project based learning roadmap.md on 22 Dec 2026. docs/BRIEF.md overrides it where they differ. -->

> **Domain note.** Harden the P18 agent, which is now an after-hours medical answering line, not a dental clinic.

### P20 · Production Hardening: Docker, tracing, load tests, failover and a cost dashboard

*Phase 4 · 15-20 h (est.) · $0-10 · source: systems notes Project 6*

**Goal.** Make the P18 agent operable: containerize it, trace every turn end to end, load-test to the free-tier ceiling and beyond with local models or mocks, survive provider failures and deploys, and show cost per call live.

**Concepts, explicit.** Docker multi-stage builds; process-per-session vs multi-session workers; sticky routing for stateful sessions; graceful drain on SIGTERM (finish in-flight calls); an idle warm pool to avoid cold starts; OpenTelemetry spans (conversation → turn → STT/LLM/TTS/tool) exported to Jaeger or Langfuse; Prometheus metrics (active sessions, per-stage TTFB histograms, provider error rates) plus Grafana; load-test phases (baseline, ramp, stress, spike, soak, recovery); circuit breakers, timeouts and provider fallback (secondary STT/TTS/LLM); rate limits and 429 handling with jittered backoff (no retry storms); cost attribution (STT minutes, LLM tokens, TTS characters, telephony minutes, infra).

**Concepts, implicit.** UDP port ranges and TURN in containers; memory leaks visible only in soak tests; load-generator saturation (Hamming warns the generator CPU can max out before the system under test does); GPU vs API economics (self-hosted STT/TTS pays off only at high, steady utilization; hosting is under 1% of cost per the primer).

**Prerequisites.** P18 and P19 (the harness becomes the load generator).

**Deliverables.** (1) `docker compose up` brings up the whole stack. (2) A Grafana dashboard with V2V p50/p95/p99, per-stage TTFB, active calls, error rates and cost/min. (3) A trace screenshot of one interrupted turn showing `turn.was_interrupted=true`. (4) A load-test report (baseline → ramp to 5 real concurrent sessions, then 50-200 mocked sessions) with the bottleneck identified. (5) Chaos results: kill the TTS provider mid-call and confirm fallback; send SIGTERM mid-call and confirm the call completes. (6) A cost-model spreadsheet: cost/min at 1k, 10k and 100k minutes/month for API-only vs partially self-hosted STT/TTS.

**Milestones.** M1 (3 h) containerize plus health/readiness endpoints. M2 (3 h) OTel tracing plus Jaeger. M3 (4 h) Prometheus/Grafana plus cost metering. M4 (4 h) load tests with mocks. M5 (3 h) failover, drain and chaos. M6 (2 h) cost model.

**Stack.** Docker Compose (agent, Jaeger, Prometheus, Grafana, Redis for session checkpoints); Pipecat `enable_tracing=True` + `enable_metrics=True`, or LiveKit metrics/OTel; the P19 caller harness or Locust/k6 as the load driver; for scale beyond the free tier, local mock STT/TTS/LLM services with injected latency distributions. Kubernetes (kind/minikube) is a stretch.

**Datasets.** P19 scenarios as load; mock latency distributions fitted to your P16-P19 traces.

**Acceptance criteria (adapted from Hamming's gates).** [S] p95 V2V at target concurrency < 1.5× the single-call baseline. [S] Call setup success ≥ 99% over the ramp. [V] Zero orphaned sessions after the recovery phase. [E] Flat RSS over a ≥ 1 h soak at 60-80% of peak. [E] TTS failover restores agent audio in ≤ 2 s without dropping the call. [V] SIGTERM drain drops 0 active calls. [E] Dashboard cost/min within ±10% of provider usage dashboards for a 10-call sample.

**Compute and cost.** Laptop Docker; $0-10.

**Resources.** [Pipecat OpenTelemetry docs](https://docs.pipecat.ai/server/utilities/opentelemetry) (install `pipecat-ai[tracing]`, Jaeger locally; spans conversation → turn → service; turn spans carry `turn.number`, `turn.duration_seconds` and `turn.was_interrupted`) and [metrics](https://docs.pipecat.ai/guides/fundamentals/metrics) (TTFB as `metrics.ttfb` in seconds, requires `enable_metrics=True`; [Langfuse](https://langfuse.com/integrations/frameworks/pipecat) calls it `metrics.ttfb_ms`, a conflict); [Hamming load-testing guide](https://hamming.ai/resources/voice-agent-load-testing-guide) (baseline 1-5 calls for 20-30 min, ramp 10%→150% of peak in steps, stress 100-200%, spike, soak at 60-80% for 4-8 h, recovery; gates p95 at peak under 1.5× baseline, call setup ≥ 99%, task completion within 5% of baseline; failure modes include provider 429s, memory leaks, orphaned WebRTC sessions, retry storms, "TTS saturation: agent 'thinks' then stays silent," "LLM queue: first-token latency grows before errors"; tools k6, JMeter, Locust, Prometheus, Grafana); the [primer](https://voiceaiandvoiceagents.com/) on deployment (serverless "generally not possible"; Docker plus Kubernetes with long drain; an idle pool; one agent per VM CPU with RAM at 2× the max one agent uses; hosting "less than one percent" of cost) and on cost (speech-to-speech ≥ $0.20/min, hosted platforms about $0.10/min, optimized at-scale about $0.02/min; a self-hosted Deepgram + GPT-4o + Cartesia example at about 2.5¢/min, roughly ¼ STT, ¼ LLM and ½ TTS); [Outcome School](https://outcomeschool.com/blog/design-a-real-time-voice-ai-agent) on scaling (sticky routing; "a few hundred calls" per orchestrator; separate GPU pools with continuous batching; Redis checkpoints and backup providers; degradation to smaller models or a hold message).

**Stretch goals.** Deploy to a single cloud VM or Pipecat Cloud / LiveKit Cloud agents; a multi-region latency test; a Kubernetes HPA on the custom metric "active sessions per pod"; self-host faster-whisper as a streaming service on one GPU and measure concurrent-stream capacity (the researchers found no authoritative public data on GPU break-even points, so this is original measurement).

**Interview questions it prepares you for.** "How do you deploy without dropping calls?" "How do you autoscale stateful sessions?" "p99 doubled after a deploy with no model change; diagnose it" (compiled from OpenAI, Amazon, Databricks and Perplexity reports). "Walk me through your cost per minute." "GPU self-host vs API?" "What do you trace per turn?" "Design a load test for voice." "Your users are in India and your models are in us-east; what do you do?" "Back-of-envelope: 1M calls/day at 5 minutes average: concurrency, bandwidth, storage, GPU pools?" "Chunked prefill or disaggregated prefill/decode: when do they help tail latency?" (compiled Moonshot and Groq reports; reading only).
