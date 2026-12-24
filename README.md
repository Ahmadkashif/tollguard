# Tollguard

Stops SIP toll fraud before the weekend bill, on a production-hardened voice stack.

P20 of a 20-build voice AI portfolio: **Production Hardening**. Written with Claude Code; `CLAUDE.md` holds the rules the agent follows.

**Customer:** Small hosted-voice and UCaaS providers and their small-business customers.

**The problem, in their words** (paraphrased from research notes): "SIP credentials guessed on Friday night; premium-rate calls all weekend; a bill we can't pass on."

**Status:** Built and drilled on this machine only. Every dollar is simulated at invented rates. It has never been on a real phone network.

**The number:** in the drill I tuned on, the loss was **10.02 dollars** (median of 5 live runs) against a limit of 10, so at most 3 cents over. The block came **67.8 s** after the first fraudulent call. In a sealed drill I didn't tune on, the loss was **24.31 dollars**, the block came after 90.3 s, and 1 of 22 honest customers was cut off.

## What it does

A thief guesses the password of a phone account and calls expensive numbers abroad. The small provider owes the bill. Tollguard sits at the provider's gateway and does five things:

1. **Lockout.** Five failed logins in 300 s lock the account, and separately the address, for 15 minutes.
2. **Call limits.** Each account may have 3 calls at once and start 6 a minute.
3. **Spend alarm.** It counts finished calls and calls that are still going. At 10 dollars in 24 hours it blocks the account and ends its calls.
4. **Provider limit.** At 25 dollars in 24 hours for all calls abroad together, it blocks calls abroad for everybody.
5. **Always allowed.** The nurse and emergency are reachable even from a blocked account. The numbers are compared whole, never by prefix.

Around it runs P18's medical phone agent in containers, with metrics, traces, a backup voice, checkpoints and a front that can move callers to a second worker.

## Fraud results

| Drill, live in containers | Dollars lost | First fraud call to block | Honest customers blocked |
|---|---|---|---|
| A, tuned on, the gateway blocks, 5 runs | 10.00 to 10.03, median 10.02 | 67.7 to 67.9 s | 0 of 22 |
| A, a Grafana alert blocks, 5 runs | 12.70 to 13.75, median 13.27 | 85.7 to 92.7 s | 0 of 22 |
| **B, not tuned on, all defences, one try** | **24.31** | **90.3 s** | **1 of 22** |
| B, without the provider limit, one try | 30.03 | 111.9 s | 0 of 22 |
| B, a Grafana alert blocks, one try | 31.51 | 120.9 s | 0 of 22 |

- **Drill A** uses the same script and seed each time. Its spread is timing, not different attacks.
- **Drill B** is one draw. A script chose and sealed it before the limits were frozen. In B, no account reached its own 10 dollars. The provider limit stopped it. The cut-off customer's 0.73 dollars counted toward that limit too.
- **The two locks are separate defences.** In B, 8 of 11 addresses were locked because each tried two accounts. The other 3 tried one account each, and all 3 got in.
- **Run after seeing B:** the same attack from 19 addresses, once, on the simulated clock. No lock helped, 15 accounts were taken, and the provider limit held the loss at 24.55 dollars. It is not part of the result.
- **The Grafana arm of B** is compared with "without the provider limit": 1.48 dollars and 9 s worse. An image build and a simulation of mine ran beside part of it, so I can't rule out the overlap.
- **A simulated weekend** with no defence lost 111,590 invented dollars. Call limits alone: 33,478. The alarm: 10. Calls abroad off by default: 0, but one customer has to ask first.

## Load and restart results

Measured on 8 logical CPUs that share physical cores with other work.

| Real calls at once | First sound, p95 | Longest quiet inside an answer, p95 |
|---:|---:|---:|
| 1 | 958 ms | 1.0 s |
| 2 | 986 ms | 1.0 s |
| 3 | 969 ms | 1.7 s |
| 5 | 966 ms | 2.4 s |
| 8 | 970 ms | 3.8 s |
| 12 | 1015 ms | 6.8 s |

- **The service takes 5 calls at once.** My rule, first sound under 1.5 times the baseline, still held at 12, and I tried no more. I chose 5 after seeing the quiet stretches. It is stricter than the rule.
- **With mocked speech and voice,** 50 calls at once fit. At 100, the p95 was 13.2 s and no call reached the nurse. The agent used one full core, so its single Python loop is the likely limit. Never compare these with the real calls.
- **Restart, three sets of 10 mocked rounds.** No open call on the stopping worker was lost (27, 27 and 26).
  - First: 1 of 20 new callers was turned away with the busy sentence. Likely cause, not proven: the healthy worker was slow to say "ready".
  - Second: all 20 were served, but 4 callers were put on the ring-back list by mistake. The front took a slow worker for a dead one.
  - Third: clean. A silent worker now gets 20 checks, about 40 s, before it counts as dead. I chose that after seeing the second set.
- **The voice breaks, 5 real calls each way.** When it says "error", the longest silence was 0.94 s, and the target was 2 s. When it says nothing, the caller hears 7.1 to 7.2 s of silence before the backup speaks. That misses the target: this CPU's healthy voice is so slow that the limit has to be 8 s. No call was dropped. As an extra, one longer call for each fault went on to the nurse, and the backup voice spoke the two live sentences of the brief, as the meter and the code show. The other two are recordings.
- **One hour with 20 mocked calls at once, four times** (memory only, growth counted from minute 10, target under 5%):
  1. Failed. All 681 calls reached the nurse, but memory grew 133% and 237 tasks were left over.
  2. Failed. The agent was killed at its 2.5 GB limit after about 51 minutes. 390 calls had reached the nurse, 20 were cut off.
  3. No result. My caller program crashed after about 17 minutes.
  4. The task leak is gone: about 250 tasks for the whole hour, and the normal 5 at the end. **Memory still missed the target:** the fitted line rose 14.2%. 707 of 721 calls reached the nurse. The other 14 began in the first 2 minutes, at a load of 24. Of those, 7 callers heard nothing for 345 s, which is a known gap.
- **What leaked:** the agent sent sound to a phone that had just hung up, and the failed send hid the hang-up from the reader. A small test reproduces it (`tests/test_hangup.py`). P20 also works around three other P18 bugs: a nurse who presses 1 early, a caller who hangs up while the nurse's phone rings, and a crash in the pretend phone company. Each has a test.
- **A crash during the greeting, 2 mocked rounds:** 4 calls were cut and all 4 callers were on the ring-back list. 2 more callers got no answer within 5 s, before the crash, and are not on it. The cause is an open question.
- **A crash 38 s after the callers begin, 2 mocked rounds:** 4 calls were cut. All 4 callers were on the ring-back list, with 4 or 5 saved answers each.
- **Not done: a load run with P19's harness.** P19 builds P18's call inside its own process, so it can't ring an agent in a container without an adapter. All load here comes from P18's callers.

## Run it

From this folder:

```
./vl -m p20_production demo                # the drill on the dashboard, then one call to the nurse, with sound
./vl -m p20_production demo --skip-call    # only the fraud drill
./vl -m p20_production drill --name a      # the drill without containers
./vl -m p20_production weekend --arm all   # Friday to Monday on a simulated clock
./vl -m p20_production down                # stop the containers
./vl -m pytest p20_production -q
```

Pages, on this machine only: Grafana `http://127.0.0.1:3020`, Prometheus `http://127.0.0.1:9020`, Jaeger `http://127.0.0.1:16020`. Every setting is a flag: `./vl -m p20_production --help`.

`./vl` runs the shared environment of the study-track workspace on 8 of the 16 cores at low priority. The agent also needs P1, P3, P10, P16 and P18 beside this folder, and the shared data. It checks P18 against a pinned commit and stops if that differs.

## The containers

No container could make a connection out: tests try three outside addresses from each one. Published ports are on 127.0.0.1 only. Before the agent starts, 6 to 7 GB of memory must be free, and the command checks that.

| Image | Size | Remove it |
|---|---|---|
| `p20-tollguard/agent:1`, built here | 2.51 GB | `docker rmi p20-tollguard/agent:1` |
| `p20-tollguard/drill:1`, built here | 235 MB | `docker rmi p20-tollguard/drill:1` |
| Grafana 13.0.16 | 1.5 GB | `docker rmi grafana/grafana@sha256:343f1c8f6d343d50682e44cdf46caeb8bbd092af06853e60246f6a48ad967657` |
| Prometheus 3.17.0 | 401 MB | `docker rmi prom/prometheus@sha256:d186bac2228c7c13e8e5f882c19239eaea083061282dc8e9586450fcea049bc9` |
| Jaeger 2.23.0 | 180 MB | `docker rmi jaegertracing/jaeger@sha256:1d157a0fa25fb0e1588427522031bce7aad80152800df62772511b8b4916140e` |
| Redis 8.8.6 | 164 MB | `docker rmi redis@sha256:87f79724647cd38fd69a2d9fd3ddc0b5f4e0957e2357fa2e1484b1b1ae9ea8ce` |
| Python 3.12 slim, the base | 177 MB | `docker rmi python@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd` |

Together they take 4.76 GB, because the two built images share layers with the base. Run `down` first. Docker also keeps a build cache. On this machine it is shared by all projects, and I can't tell which part is from this one. `docker buildx du` shows it. `docker builder prune` clears the unused cache of **every** project, so decide that yourself.

## Read more

- `docs/BRIEF.md`: the customer brief: what changes, the demo, the number, what not to claim.
- `docs/SPEC.md`: the full project spec from the roadmap.
- Deck: `../../study-track/tours/p20.html`
- `CLAUDE.md`: the rules the building agent follows.

## Licence

Code and docs: MIT (see `LICENSE`). Third-party data and anything derived from it keep their own licences, listed in `NOTICE.md`.

## Contributing

Commits and pull requests follow `~/Desktop/code/GITHUB-WORKFLOW.md`. Read it before any git or GitHub command.
