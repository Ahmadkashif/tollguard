# Customer brief: P20 Production Hardening (Tollguard)

Written 22 Dec 2026. The customer problem was picked from a research vault of real-world problems; this brief aims the build at it.

**Scope:** Small add-on

**Customer:** Small hosted-voice and UCaaS providers and their small-business customers

**The problem, as the customer would put it** (a paraphrase from research notes, not a quote from a real person): "SIP credentials guessed on Friday night; premium-rate calls all weekend; a bill we can't pass on."

**Evidence:** Line backed by a URL. Research vault entry `niches/telecom-resellers/smb-hosted-voice-ucaas/fix.md`.

## What changes in the build

- Add a toll-fraud drill inside the Docker stack. A scripted burst of failed SIP registrations hits your own local test registrar (or a mock), then calls go out to premium-rate test prefixes.
- Defences: lock out after repeated failures, rate-limit calls per account, and add a spend alarm on the cost dashboard that blocks outbound calls at a threshold.

## The demo you show

Run the drill and watch the Grafana panel: the guesses, the lockout, the spend climbing, the alarm, the block.

## The number that answers the pain

Simulated dollars spent before the block, and seconds from the first fraudulent call to the block (at mock rates).

## Interview line

> Toll fraud hits on Friday night because nobody is watching, so my spend alarm blocks the calls instead of just paging someone.

## Limits and guardrails

- Attack only your own local stack, with mock rates and fake numbers.
- The $38.95B is the CFCA's 2023 figure as quoted on a TransUnion blog. Cite it that way.
