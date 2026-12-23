# Tollguard

Stops SIP toll fraud before the weekend bill, on a production-hardened voice stack.

P20 of a 20-build voice AI portfolio: **Production Hardening**. Written with Claude Code; `CLAUDE.md` holds the rules the agent follows.

**Customer:** Small hosted-voice and UCaaS providers and their small-business customers.

**The problem, in their words** (paraphrased from research notes): "SIP credentials guessed on Friday night; premium-rate calls all weekend; a bill we can't pass on."

**Status:** Not started.

## Run it

From this folder, once it is built:

```
./vl -m p20_production demo
./vl -m pytest p20_production -q
```

`./vl` runs the shared environment of the study-track workspace on 8 of the 16 cores at low priority. Outside that workspace, use any Python 3.12 environment with numpy, scipy, torch (CPU) and the packages in `requirements-extra.txt`.

## Read more

- `docs/BRIEF.md`: the customer brief: what changes, the demo, the number, what not to claim.
- `docs/SPEC.md`: the full project spec from the roadmap.
- Deck: `../../study-track/tours/p20.html`
- `CLAUDE.md`: the rules the building agent follows.

## Licence

Code and docs: MIT (see `LICENSE`). Third-party data and anything derived from it keep their own licences, listed in `NOTICE.md`.

## Contributing

Commits and pull requests follow `~/Desktop/code/GITHUB-WORKFLOW.md`. Read it before any git or GitHub command.
