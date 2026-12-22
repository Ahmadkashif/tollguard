# Tollguard

Stops SIP toll fraud before the weekend bill, on a production-hardened voice stack.

P20 of the voice AI study track: **Production Hardening**. Private repo.

**Customer:** Small hosted-voice and UCaaS providers and their small-business customers.

**Their pain:** "SIP credentials guessed on Friday night; premium-rate calls all weekend; a bill we can't pass on."

**Status:** Not started.

## Run it

From this folder, once it is built:

```
./vl -m p20_production demo
./vl -m pytest p20_production -q
```

`./vl` runs the shared voicelab environment on 8 of the 16 cores at low priority.

## Read more

- `docs/BRIEF.md`: the customer brief: what changes, the demo, the number, what not to claim.
- `docs/SPEC.md`: the full project spec from the roadmap.
- Deck: `../../study-track/tours/p20.html`
- `CLAUDE.md`: the rules the building agent follows.
