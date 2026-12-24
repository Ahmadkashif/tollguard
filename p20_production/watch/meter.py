"""What a call would cost on real services, added up while it runs. Every figure is an estimate.

What it is: P18's dated price table times this call's own minutes, letters and
turns. `recount` does the same sum from a saved row, in another way.
Why it exists in a voice agent: cost per minute is the number a customer
compares. If it lives in a spreadsheet, nobody notices when it doubles.
"""
from __future__ import annotations

from p18_phoneagent.cost import LETTERS_PER_TOKEN, PRICES, SYSTEM_TOKENS

TELEPHONY, SPEECH, VOICE, MODEL = "phone lines", "speech to text", "voice", "language model"


class Meter:
    """The call so far. This build's agent uses no language model by default, but the estimate prices one per turn, as P18's does."""

    def __init__(self):
        self.letters, self.tokens_in, self.tokens_out = 0, 0.0, 0.0

    def turn(self, said: str) -> None:
        self.tokens_in += SYSTEM_TOKENS + self.letters / LETTERS_PER_TOKEN      # it reads the whole talk again
        self.letters += len(said)
        self.tokens_out += len(said) / LETTERS_PER_TOKEN

    def brief(self, words: str) -> None:
        self.letters += len(words)

    def dollars(self, minutes: float, nurse_minutes: float = 0.0) -> dict[str, float]:
        p = {name: price.dollars for name, price in PRICES.items()}
        return {TELEPHONY: minutes * (p["inbound"] + p["stream"] + p["recording"]) + nurse_minutes * (p["outbound"] + p["stream"]), SPEECH: minutes * p["stt"],
                VOICE: self.letters / 1000 * p["tts"], MODEL: self.tokens_in / 1e6 * p["model_in"] + self.tokens_out / 1e6 * p["model_out"]}


def recount(said: list[str], brief: str, minutes: float, nurse_minutes: float) -> float:
    """The same bill from the saved words, line by line, to check the meter's sums."""
    p, total, before = PRICES, 0.0, 0
    for line in said:
        total += (SYSTEM_TOKENS + before / LETTERS_PER_TOKEN) * p["model_in"].dollars / 1e6 + len(line) / LETTERS_PER_TOKEN * p["model_out"].dollars / 1e6
        before += len(line)
    total += (before + len(brief)) * p["tts"].dollars / 1000
    for name, amount in (("inbound", minutes), ("stream", minutes + nurse_minutes), ("recording", minutes), ("stt", minutes), ("outbound", nurse_minutes)):
        total += p[name].dollars * amount
    return total


def check(path: str) -> None:
    """The meter fed turn by turn, next to the recount, for every saved call of P18."""
    import json
    from pathlib import Path
    print(f"ESTIMATES from list prices. {'call':>8}{'minutes':>9}{'meter':>10}{'recount':>10}{'apart':>9}")
    worst = 0.0
    for line in Path(path).read_text().splitlines():
        row = json.loads(line)
        said, minutes = [t["said"] for t in row["turns"]], row["seconds"] / 60
        nurse = sum(ms for step, ms in (row["steps_ms"] or {}).items() if not step.startswith(("last_answer", "ringing"))) / 60_000
        meter = Meter()
        for words in said:
            meter.turn(words)
        meter.brief(row["brief"])
        live, again = sum(meter.dollars(minutes, nurse).values()), recount(said, row["brief"], minutes, nurse)
        worst = max(worst, abs(live - again) / again)
        print(f"{row['call']:>36}{minutes:>9.2f}{live:>10.4f}{again:>10.4f}{abs(live - again) / again:>9.2%}")
    print(f"worst difference {worst:.2%}. The target is 10%. This checks my arithmetic. It is not a provider's bill.")


def main() -> None:
    import argparse
    from p18_phoneagent import OUTPUT_DIR as P18_OUTPUTS
    parser = argparse.ArgumentParser(prog="p20_production.watch.meter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls", default=str(P18_OUTPUTS / "calls_dev.jsonl"), help="a file of saved P18 calls")
    check(parser.parse_args().calls)


if __name__ == "__main__":
    main()
