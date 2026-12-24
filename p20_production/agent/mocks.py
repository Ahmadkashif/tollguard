"""Speech and voice without models: they wait as long as the real ones did, then return something plausible.

What it is: delays drawn from a saved file of real ones, an answer that fits
the question, and a tone for sound. The speech detector stays real.
Why it exists in a voice agent: one CPU can't run 100 real calls. Mocks take
the models away and leave the plumbing, so the load test finds the limit of
the loop and the sockets. A mock never queues, and a real provider does.
"""
from __future__ import annotations

import asyncio
import json
import random

import numpy as np

from p18_phoneagent import AGENT_RATE_HZ
from p18_phoneagent.handoff import NO_DANGER, PRESS_ONE
from p18_phoneagent.hearing import HINTS
from p18_phoneagent.intake import GREETING, READY_MADE
from p20_production import DATA_DIR, SEED

DELAYS = DATA_DIR / "delays.json"       # milliseconds, from real runs. The file says which
S_PER_LETTER = 0.06
TONE_HZ, TONE_SIZE = 220, 0.2
ANSWERS = {"symptom": "I have a rash.", "duration": "For about two days.", "yes_no": "Yes, that's right.", "danger": "No.", "birth_date": "June 5, 1983.",
           "name": "Nora Quill, Q-U-I-L-L.", "words": "Queen, Uncle, Ice, Lemon, Lemon.", "callback": "555-0123.", "go_on": "Mm-hmm."}
assert set(ANSWERS) == set(HINTS)


def tone(text: str, s_per_letter: float = S_PER_LETTER) -> bytes:
    t = np.arange(int(max(0.4, len(text) * s_per_letter) * AGENT_RATE_HZ)) / AGENT_RATE_HZ
    return (np.sin(2 * np.pi * TONE_HZ * t) * TONE_SIZE * 32767).astype("<i2").tobytes()


class MockHearing:
    """The question decides the answer, as P18's hints do for the real one."""

    def __init__(self, delays_ms: list[float], seed: int = SEED):
        self.delays_ms, self.random, self.kind, self.waiting_text = delays_ms, random.Random(seed), "symptom", None

    def expect(self, kind: str) -> None:
        self.kind = kind

    async def transcribe(self, pcm: bytes) -> str:
        if self.waiting_text is not None:
            text, self.waiting_text = self.waiting_text, None
            return text
        kind = self.kind
        await asyncio.sleep(self.random.choice(self.delays_ms) / 1000)
        return ANSWERS[kind]


class MockVoice:
    def __init__(self, delays_ms: list[float], seed: int = SEED, s_per_letter: float = S_PER_LETTER):
        self.delays_ms, self.random, self.s_per_letter = delays_ms, random.Random(seed), s_per_letter

    async def speak(self, text: str) -> bytes:
        await asyncio.sleep(self.random.choice(self.delays_ms) / 1000)
        return tone(text, self.s_per_letter)


class MockModels:
    """Fits where P18's `Models` goes."""

    def __init__(self, extra: tuple[str, ...] = (), delays: dict | None = None, s_per_letter: float = S_PER_LETTER):
        delays = delays or json.loads(DELAYS.read_text())
        self.stt, self.kokoro = MockHearing(delays["stt_ms"]), MockVoice(delays["voice_ms"], s_per_letter=s_per_letter)
        self.ready = {text: tone(text, s_per_letter) for text in (GREETING, *READY_MADE, NO_DANGER, PRESS_ONE, *extra)}
        self.searcher, self.model = None, None

    def close(self) -> None:
        pass
