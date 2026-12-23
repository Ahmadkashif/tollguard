# PLAN: P20 Production Hardening (Tollguard)

Status: waiting for approval, 23 Dec 2026. "Checked" means looked up or run read-only on 23 Dec 2026. Every other size, time and price is an estimate. Nothing has been installed, pulled or built.

## The short version

- Tollguard puts P18's medical phone agent in a Docker stack, watches it, loads it, breaks it, and attacks its phone accounts with a scripted toll-fraud drill.
- The headline has two parts: simulated dollars spent before the block, and seconds from the first fraudulent call to the block. Rates are invented.
- There are two drills. I tune on A. You choose B's numbers, and I don't see them until my thresholds are committed.
- **The block must not cut the nurse off.** P18's warm transfer is an outbound call. So a blocked account can still reach the nurse and emergency numbers. A test makes a transfer while the block is on.
- Docker works for this user without sudo (checked). So the plan is a real `docker compose up`.
- Downloads: 621 MB of images (checked), plus about 250 MB of Python wheels for our own image. Ten new Python packages. A dry run lists no change to an installed one.
- Everything except one load run can be built before P19 is finished.

## a. Scope

**From the customer brief (wins over the spec)**

- A burst of failed SIP registrations against our own test registrar, then calls to premium test prefixes.
- Three defences: lockout, call limits per account, and a spend alarm that blocks.
- The demo on a Grafana panel: guesses, lockout, spend climbing, alarm, block.

**From the spec, kept:** the compose stack, health and readiness, traces per turn, Prometheus and Grafana, a load test, provider failover, graceful drain, a soak, and a cost model.

**Changed or left out**

| Spec | Here | Why |
|---|---|---|
| Pipecat's tracing and metrics | The same span and field names, written by hand | P18 has no framework |
| Real providers, free-tier ceiling | Local models, then mocks | No accounts, no money |
| Dashboard cost within 10% of the provider's | The live meter against a separate recount of 10 saved calls | There is no provider bill. This checks my arithmetic, not a provider |
| P19 as load generator | P18's carrier and callers first. P19's harness for one final run | P19 isn't finished |
| Spreadsheet | CSV, plus a table in the deck | No new package |
| Kubernetes, cloud VM | Left out | Stretch |

**What the $38.95B is.** It is the CFCA's 2023 figure, as quoted on a TransUnion blog. It covers all telecom fraud, not only toll fraud, and the deck says so in the same sentence. A search result also says that a newer CFCA figure exists. I won't use it unless you ask.

## b. Files and modules

```
p20_production/
  __init__.py       constants with units, paths, seeds
  __main__.py       argparse CLI
  pins.py           P18 at 5fea6b7, P19 later: file hashes, checked before every run
  agent/
    worker.py       the agent as a service: many calls, admission limit, /health, /ready
    session.py      one call, built from P18's parts, with the caller taken out
    front.py        answers the carrier's webhook and picks a worker
    drain.py        SIGTERM: refuse new calls, finish the old ones
    providers.py    speech and voice behind timeouts, a circuit breaker and a backup
    mocks.py        fake speech and voice with delays fitted to P18's saved calls
    checkpoint.py   the call's details in Redis after every turn
  watch/
    spans.py        conversation > turn > speech / answer / voice / tool
    metrics.py      histograms and counters
    meter.py        cost per call and per minute, from the dated price table
  fraud/
    sip.py          a small SIP reader and writer: REGISTER, INVITE, BYE, digest login
    registrar.py    the test registrar and outbound gateway
    guard.py        lockout, call limits, spend alarm, block
    rates.py        the mock rate table
    drill.py        the attacker and the normal customers
    weekend.py      the same guard on a simulated clock, for a whole weekend
  load/
    generator.py    P18's carrier and callers against the worker
    phases.py       baseline, ramp, stress, spike, soak, recovery
    chaos.py        kill the voice, send SIGTERM, kill a worker
  costmodel.py  report.py  demo.py  drills.py
  tests/  outputs/  data/rates.csv  data/drill_a.yaml  data/drill_b.yaml  data/thresholds.yaml
docker/
  compose.yaml  agent.Dockerfile  prometheus.yml  jaeger.yaml  grafana/ (data source, dashboards, alert rule)
```

**P18 is imported, never edited.** Three facts from its source shape this build:

1. `session.Call` holds the agent, the carrier and the scripted caller in one object. A service can't contain its own caller. So `agent/session.py` puts P18's parts together again without the caller. A test runs P18's dev calls through both and compares the summaries.
2. The speech-to-text object holds state for the current call (found by P19). Each call gets its own ears, and the voice is shared.
3. P18's fake carrier only dials `ws://127.0.0.1`. The load container therefore shares the agent's network namespace, and P18's check stays as it is.

**Pins.** `pins.py` works like P19's `target.py`: a hash of every P18 source file at 5fea6b7, and the commits of P1, P3, P10 and P16. Every results row stores the pin. A mismatch stops the run. P19's pin is empty until you send me its frozen commit. Its harness can't start with an empty pin or while any window is held.

## c. The stack

**Docker, checked read-only.** `docker info` works: Engine 29.10.1, Compose 5.8.1. The user is already in the `docker` group. No setting, group or daemon file changes. Being in that group is as strong as root, so my containers get as little as possible.

| Service | Image | Download (checked) | Digest starts (checked) |
|---|---|---|---|
| `agent`, `front`, `registrar`, `load`, `drill` | Ours, on `python:3.12-slim` | 43 MB, plus wheels | `c0f2c86bffc7` |
| `redis` | `redis:8.8.6-alpine` | 40 MB | `87f79724647c` |
| `prometheus` | `prom/prometheus:v3.17.0` | 119 MB | `d186bac2228c` |
| `grafana` | `grafana/grafana:13.0.16` | 362 MB | `343f1c8f6d34` |
| `jaeger` | `jaegertracing/jaeger:2.23.0` | 57 MB | `1d157a0fa25f` |

- **Total 621 MB compressed, about 2 GB unpacked (estimate). Our image is about 0.7 GB more (estimate).** All of it counts toward the 5 GB. It sits in Docker's own storage, not in `data`.
- The compose file pins full digests, not only tags.
- **Models are never in an image.** `data` is mounted read-only. P18 needs no torch at import (checked), which keeps the image small.
- **Ports.** Only Grafana, Prometheus, Jaeger and the nurse's screen are published, each as `127.0.0.1:port`. The SIP port is never published. A test reads the compose file and `docker port`, and fails on any other address.
- **No way out.** The stack's network has outbound address translation switched off, so containers should not reach the internet. I haven't tested that together with published ports. M1 tests both. If they conflict, I report it.
- **Grafana stays local.** Usage reports, update checks, news, avatars and plugin installs are off. Everything is set up from files. It shows dashboards without a login, to 127.0.0.1 only. A test looks for outbound connection attempts in its log.
- Containers run as a normal user, with a read-only file system, no added rights, no Docker socket, and limits on memory and CPU.
- **Other people's Docker things.** This machine holds 58 images and a running container that aren't mine. Everything I make carries the project name `p20-tollguard`. I stop and remove only those, by name, and never prune.
- The stack comes down after every session.

**If Docker fails later,** the same modules run as local processes under `./vl` with the same ports. That loses the container limits, the network block and the "one command brings it all up" claim. Grafana and Prometheus would be replaced by one local page. The deck would say so.

## d. The fraud drill

**Safety**

- The registrar is written from scratch and carries no sound. Nothing connects to a real provider.
- **Numbers can't exist.** Premium destinations start with `+0`. No country code starts with 0. Ordinary numbers are 555-01xx. Code refuses anything else.
- The attacker is a script for this registrar only. It has no address option. It runs in the registrar's network namespace, talks to 127.0.0.1, and stops unless the registrar proves it is the test one. Its word list is about 20 invented passwords.
- Different attackers come from different loopback addresses, such as 127.0.0.2.

**Mock rates**, in `data/rates.csv`, marked "invented, 23 Dec 2026":

| Destination | Dollars a minute |
|---|---|
| Ordinary (555-01xx) | 0.01 |
| Far away (`+01`) | 0.15 |
| Premium A (`+07`) | 0.90 |
| Premium B (`+08`) | 3.00 |

They come from no price list. I read no live rate. Spend counts by the second, **including calls still in progress**. Counting only finished calls is a fault you can switch on, and it shows why the alarm can be late.

**The defences, with starting values (tuned on A, then frozen)**

| Layer | Starting value |
|---|---|
| Lockout | 5 failures in 5 minutes locks the account and that address for 15 minutes |
| Call limits | 6 new calls a minute and 3 at once, per account |
| Spend alarm | 10 dollars in a day per account: refuse new paid calls and end the live ones |
| Always allowed | The nurse's number and emergency numbers. The drill never dials an emergency number |

- State lives in Redis, so a restart doesn't reset the spend. A test restarts the registrar in the middle of a drill.
- **The block is made by the gateway itself.** Grafana only shows it. As a second arm, the same rule runs as a Grafana alert that calls back to the gateway. The table compares the two. I expect the second to be slower by its checking interval.
- **The cheapest defence is to keep premium numbers off** unless the customer asks. That gives 0 dollars, so it is its own row, not the headline. In the drills the account has them switched on.

**Drill A (tuning).** A lockout that works stops a simple burst, and then there is no fraud to measure. So A has two parts:

1. A burst against a strong account. The lockout should stop it.
2. An account whose password is its own extension number, found on the second guess. Then premium calls start, as fast as the gateway allows.

**Drill B (not tuned on).** Slow guessing across several accounts, below the lockout's window, then a few calls from each, below the limits.

- I write only the shape and the allowed ranges: 5 to 20 accounts, 60 to 180 s between guesses on one account, 1 to 3 calls at once, and either premium rate.
- **You choose the numbers and the seed, and keep them from me** until the thresholds are committed. Then you send me `drill_b.yaml` and commit it.
- I know the shape, so B is not fully blind. The deck says so.
- My guess: the alarm still works per account, but the total is up to the number of accounts times 10 dollars. A limit for the whole provider would be the fix. If B shows that, it is reported as a miss, not fixed and rerun.

**Normal customers run beside both drills:** 20 accounts with ordinary calls, one with a busy evening, and one with a real far-away call. Any of them locked or blocked is a false block, and is counted.

**What is measured**

| Number | Definition |
|---|---|
| Seconds to the block | From the first fraudulent call accepted to the moment new ones are refused and live ones are ended |
| Simulated dollars before the block | Everything that account spent on fraudulent calls, up to the last one ended |
| Guesses before the lockout | Count |
| False blocks | Of 22 normal accounts |

- Each drill runs 5 times live with frozen seeds. Run 1 is the official result. The range of all 5 sits beside it.
- **Each layer alone and all together:** none, lockout, limits, alarm, all.
- "No defence, Friday 18:00 to Monday 08:00" can't run live. `weekend.py` runs the same guard code on a simulated clock. That dollar figure depends completely on my rates and call pattern, so it is labelled "simulated weekend".

## e. Load, failover and drain

**Load.** Real models first, then mocks.

| Phase | What | Expectation |
|---|---|---|
| Baseline | 1 real call, 10 times | About 0.9 s to the first sound, as in P18 |
| Ramp | 1, 2, 3, 5 real calls | p95 under 1.5 times the baseline: probably missed at 5 on this CPU |
| Stress | 50, 100, 150, 200 mocked calls | Finds the limit of the Python loop and the WebSockets |
| Spike | 10 to 100 mocked calls at once | |
| Soak | 1 hour at 70% of the mocked peak | Memory flat: under 5% growth after the first 10 minutes |
| Recovery | Back to 1 call | 0 orphaned calls, tasks or sockets |

- Mock delays are drawn from P18's 30 saved test calls (`stt_ms` and `voice_ms`), including the 9.3 s one. Mocked numbers never sit in the same table as real ones.
- The generator's own CPU and its latest 20 ms tick are logged. If the generator falls behind, that row says "generator limit", not "agent limit".
- The report names the bottleneck from per-stage times, not from a guess.
- An admission limit follows from the ramp: one call too many gets a polite "please call back" sentence, not silence.

**Failover.** The voice runs behind a 1.5 s timeout and a circuit breaker. The backup is espeak-ng, already installed: robotic, but almost instant. If a probe shows that the installed library can't make sound, the backup is P16's 8-bit Kokoro. Target: sound again within 2 s, call not dropped. It is tested 10 times, always in the middle of a sentence.

**A known P18 gap this could cover.** In t09 the voice took 9.3 s and the caller heard silence. The same timeout would switch to the backup. I'll replay that sentence and report it as P20's result. P18 doesn't change.

**Drain.** SIGTERM with calls in progress: readiness goes red, the front sends new calls to the second worker, and old calls finish. Target 0 dropped, over 10 mocked rounds and 1 real call. Compose waits 6 minutes, because P18's longest allowed call is 5.5.

**Crash.** Kill a worker with no warning. The call is lost, and I say so. The details confirmed so far are in Redis, and the nurse's screen shows them with "call dropped, call back".

## f. Watching it

- **Traces:** one per call in Jaeger, one span per turn, with `turn.number`, `turn.duration_seconds` and `turn.was_interrupted`. The deck shows a real interrupted turn.
- **Dashboard 1, calls:** first sound p50, p95 and p99, time per stage, active calls, errors, dollars a minute.
- **Dashboard 2, fraud:** guesses, locks, spend per account against its limit, blocks.
- **No personal details in traces, metrics or logs.** Names, birth dates and numbers never become labels or span fields, even though these are invented. A test searches the exports for the callers' names.
- **Cost:** usage times P18's price table (list prices read on 23 Dec 2026). Every cost panel says "estimate".
- **Cost model:** 1,000, 10,000 and 100,000 minutes a month, services only against partly self-hosted. The server price is read from one public page during the build, with its date. How many calls one server holds comes from the ramp here, and is labelled as this CPU only.

## g. CLI

```
./vl -m p20_production demo                     the drill on the dashboard, about 3 minutes
./vl -m p20_production up | down | status       the stack. Down removes only this project's containers
./vl -m p20_production drill --name a|b --defence none|lockout|limits|alarm|all
./vl -m p20_production weekend                  the same guard on a simulated clock
./vl -m p20_production load --phase baseline|ramp|stress|spike|soak|recovery --calls 5 --mock
./vl -m p20_production chaos kill-voice|drain|kill-worker|restart-registrar
./vl -m p20_production cost | report | plots | pin --check
```

Knobs: `--lock-after --lock-window-s --calls-a-minute --at-once --spend-limit --block-by gateway|grafana --count-live-calls/--finished-only --premium-off --voice-timeout-s --breaker-after --drain-s --admit --seed --no-docker --play/--no-play`.

**The demo** starts the stack, opens nothing by itself, prints the dashboard's local address, and runs drill A live: guesses, lock, the weak account falls, spend climbs, alarm, block. Then P18's agent makes one warm transfer to show that the nurse can still be reached, and the demo plays the nurse's side.

## h. Packages, tests and deck

**Packages (dry run: 10 added, none changed).** `prometheus-client 0.27.0`, `opentelemetry-sdk 1.46.2`, `opentelemetry-exporter-otlp-proto-http 1.46.2` and `redis 8.2.1`, plus six small ones they need. Licences: Apache-2.0, BSD-2 and MIT for those four (checked). `opentelemetry-api` is already at 1.46.2. They are installed one at a time, with a fresh dry run before each.

**Tests**

- No Docker: the SIP digest against the RFC's own example, lockout edges, spend by the second, limits, "nurse always allowed", restart keeps the spend, the simulated clock against the live one, the breaker, drain, no personal details in spans, refused numbers, a pin mismatch.
- With the stack, marked `docker` and skipped with a reason when it is down: published addresses, no outbound access, metrics and traces arrive.
- Results against targets. A miss is a strict xfail with its reason.

**Deck, about 24 slides**

1. Friday night, and nobody is watching
2. The result: dollars and seconds
3. Watch the drill (replay of the real event log)
4. How a phone logs in: REGISTER and the digest (widget)
5. Lockout, and how slow guessing walks under it (widget)
6. Call limits
7. Spend: finished calls or live calls (widget)
8. Who should block: the gateway or the dashboard
9. The nurse must still be reachable
10. Drill B, which I didn't tune on
11. A whole weekend, simulated
12. The cheapest defence is off by default
13. What is in the stack (diagram)
14. One turn, traced
15. An interrupted turn
16. How many calls fit (widget)
17. The bottleneck, and is it the generator?
18. One hour: does the memory grow?
19. Kill the voice in the middle of a sentence (audio)
20. SIGTERM: finish the calls first (widget)
21. Retries, jitter and breakers (widget)
22. Cost per minute (widget, estimate)
23. What is not true yet
24. Code map, quiz, your day

## i. Compute

About 9 GB is available and swap is full (checked), so Amendment 3 applies.

| Part | Peak memory (estimate) |
|---|---|
| Agent with real models | 1.3 GB |
| Load generator | 0.3 GB |
| Prometheus, Grafana, Jaeger, Redis | 0.7 GB |
| Registrar, front, drill | 0.2 GB |
| **All together** | **2.5 GB** |

- Starts only with 5.5 GB available. Compose sets hard limits that add up to under 4 GB.
- **Containers don't pass through `./vl`,** so compose sets the same rules: cores 0-7, low CPU priority, threads capped. Compute means the agent and the generator, at most 2 processes. The other services are nearly idle.
- Two agents with real models never run together. Drain with two workers uses mocks.
- **The soak** shares one core between the agent and the generator, so it fits the one-thread rule and needs no window. Its peak is measured on that same one core. It gives memory, not speed.
- Building the image and pulling are done outside windows, one at a time.
- Every speed is shown with "measured on 8 logical CPUs that share physical cores with other work".

**Quiet windows: 5 of at most 25 minutes.**

| Window | Work |
|---|---|
| 1 | Baseline and ramp with real models |
| 2 | Stress, spike and recovery with mocks |
| 3 | Failover, drain, crash |
| 4 | Drills A and B, official runs |
| 5 | The final load run with P19's harness, after it is frozen, and the demo recording |

Building, tuning on A, the weekend, the soak, the layer table and all tests run outside windows.

## j. Risks and questions

1. *The dollar figure is mostly my own choice.* With a 10 dollar limit, the loss will be a little over 10 dollars. So the honest result is the overshoot, the seconds, and what B does. The deck says this on the result slide.
2. *Real fraud detection is harder.* A fixed limit is what the research note calls the old way. Here it counts live calls and blocks, but it doesn't learn a customer's pattern.
3. *My SIP is a small subset.* It tests the defences, not a real phone system.
4. *I wrote the attacker and the defence.* Drill B's hidden numbers are the only partial cure.
5. *The spec is large.* If time runs short, I cut in this order: spike, crash test, Grafana alert arm. The fraud drill, failover, drain and the ramp stay.
6. *`docker compose up` works only inside this workspace,* because it needs P18's code and the shared models. The README says so. The fraud part alone needs no models, so I'll make it a separate compose profile that a stranger can run.

**Questions for the orchestrator**

1. May I pull the five images (621 MB) and build one, under the project name `p20-tollguard`? This adds a bridge network and Docker's usual firewall rules for it while the stack is up.
2. May I install the four packages and the six they need?
3. Will you choose drill B's hidden numbers?
4. Is the rule "nurse and emergency always allowed during a block" right? I recommend it.
5. Do the four near-idle services count toward the two-process limit? The plan assumes that they don't.
6. Are 5 windows acceptable, with window 5 waiting for P19?

## k. Build order

1. **M0, no Docker:** SIP, registrar, guard, rates, drill and tests as plain processes.
2. **M1 The stack:** pull, compose, health, ports, no outbound access.
3. **M2 The agent as a service:** split from the caller, compared with P18, pins.
4. **M3 Watching:** traces, metrics, both dashboards, the meter.
5. **M4 Tune on drill A.**
6. **Freeze:** drill A, thresholds, rates and normal customers. You commit, then reveal B, and commit that too.
7. **M5 Official drills:** window 4. Then the layer table and the weekend.
8. **M6 Load, failover, drain:** windows 1 to 3, then the soak.
9. **M7 Cost model, demo, deck, README.**
10. **Waits for P19's frozen commit:** its pin, and one load run with its harness in window 5. If P19 is late, I ship without that run and say so.

## l. Added at approval (23 Dec 2026, plan committed as 6cc106f)

Where this section differs from a to k, this section wins.

1. **Docker: approved,** with full digests and the project name `p20-tollguard`. No daemon file, group or system file is edited. Nothing is pruned. Host ports are checked with `ss -ltn` first. The images stay at the end, so the owner can run the demo. The README lists them with sizes and a removal command by digest.
2. **Packages: approved.** One at a time, a dry run before each, all ten pinned.
3. **Drill B is drawn and sealed.** sha256 `7c9f71899cb502c09809de5275dfe65950071ebe11cc9864b2313dce1127edc2`. Fields not in the sealed file are drawn from my stated ranges with `random.Random(master)`, in schema order. A whole-provider limit may be added before the Freeze. Nothing changes after B runs.
4. **Always allowed: nurse and emergency.** Exact numbers from a committed file, matched after normalising, never by prefix. Allowed calls are logged and metered. A test shows that a blocked account can't reach anything else with a disguised number.
5. **Near-idle services** aren't compute processes, but their memory counts toward 4 GB. Over about 10% of a core for minutes, one counts as compute. Prometheus scrapes every 5 s or slower.
6. **Windows:** 1 to 4 in the normal line, 5 after P19's Freeze.
7. **Torch.** P16's ears and P10's search import torch inside functions. So the container is proved with one real dev call. Every package in the image has the shared environment's exact version.
8. **Grafana:** no committed password, viewer-only without a login, 127.0.0.1 only.
9. **Mounts:** `data` and the imported projects read-only, this project's outputs read-write, nothing else.
10. **Soak:** every container on the one core. It starts only with its measured peak plus 3 GB available.
11. **NOTICE** names each image and its licence.
12. **The $38.95B** is worded as in the brief. No newer figure.
13. **The headline** leads with the overshoot past the limit, the seconds, and drill B's total.

## m. Fixed before drill B was seen (23 Dec 2026)

1. **A whole-provider limit was added:** 25 dollars in 24 hours on calls abroad, all accounts together. Then calls abroad stop for everybody, and local calls go on. The reason is the shape of drill B: 20 accounts that each stay under 10 dollars could cost 200. It is not tuned. It also stops honest calls abroad, and that counts as a false block.
2. **What counts as the result of B.** The official run is all four defences with the file's own seed, once. Then the same without the provider limit, and 4 more seeds (the file's seed plus 1 to 4). They change the customers and the numbers dialled, not the attack.
3. **"Seconds to the block"** is empty if any fraud goes on after the last block. "Never blocked by their own limit" is counted apart.
4. **The Grafana arm's timing is fixed now:** Prometheus reads every 5 s, the rule runs every 10 s, with no waiting period.
5. **Drills need no quiet window.** Their seconds come from the script and from a check every 0.25 s, not from CPU speed. The load is printed with each run. So window 4 is given back.
6. **Seen while tuning.** Call limits don't lower the loss once the alarm is on. They make the block later (67.8 s against 24.5 s), because the same 10 dollars take longer to spend. So seconds alone are a poor score. Dollars come first.
7. **The seconds in drill A follow from the settings:** three calls at 3 dollars a minute reach 10 dollars after about 67 s. The live run shows that the code does what the arithmetic says.
8. **Not tuned on B:** while writing the code I ran nothing with drill B's shape except one unit test, which only checks that the file is read. It uses the lowest end of every range.
9. **Drill A was run live twice while tuning.** The first run gave 10.01 dollars and 67.7 s. Then I changed the scoring and the log format, and ran it again: 10.03 dollars and 67.9 s. Only the second is saved. Both are tuning runs.

## n. Changed after the freeze and before drill B was seen (23 Dec 2026)

1. **One bug in a frozen file was fixed:** `fraud/registrar.py`. After a crash, the gateway still knew the spend but not the phone's address. A block then closed the books and never hung up. The address is now kept beside the spend. A new test covers it. Drill A gives the same result as before on the simulated clock. `freeze.sha256` was made again.
2. **The official run of B is in containers,** with the gateway's own block. It runs once, live, with the file's own seed.
3. **What else runs live, once each:** B without the provider limit, and B with the Grafana alert in place of the gateway's own alarms. Drill A gets 5 live runs for each arm.
4. **B's 4 other seeds run on the simulated clock,** not live as section m says, and the deck will label them so. B can last up to an hour a run. This was decided without knowing how long it will be.
5. **Tuning runs in containers, drill A:** 10.01 dollars and 67.75 s with the gateway's block, 13.74 dollars and 92.6 s with the Grafana alert.
6. **B's 4 other seeds are fixed:** the file's seed plus 1, 2, 3 and 4, on the simulated clock, and labelled so.
7. **Drill B's file** was made with `finish-b` from the sealed values. The three live B runs are the only commands allowed past 3 minutes, one at a time. `docker stats` and the load are saved at the start, the middle and the end of each.

## o. Run after seeing B (23 Dec 2026)

1. **One extra, thought of after B's result was known:** B's file with only `addresses` changed from 11 to 19, once, on the simulated clock, with all four defences. The reason: in B, 8 of the 11 addresses were locked because each tried two accounts. The 3 that tried one account each were never locked, and all 3 got in. Locks per address and locks per account are two separate defences. This run is labelled "run after seeing B" and never joins the headline. No defence, threshold or score changes because of it.
