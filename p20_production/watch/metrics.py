"""The agent's numbers for Prometheus.

What it is: histograms for the moments a caller feels, gauges for load, and
the cost meter's running total. Labels are step and stage names only.
Why it exists in a voice agent: an average hides the caller who waited nine
seconds. A histogram keeps the slow end, and that is where people hang up.
"""
from __future__ import annotations

import asyncio
from collections import Counter as Count

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, ProcessCollector

SECONDS = (0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0)


class AgentNumbers:
    def __init__(self):
        self.registry = registry = CollectorRegistry()
        ProcessCollector(registry=registry)                 # memory, CPU seconds and open files of this worker
        self.tasks = Gauge("agent_tasks", "Tasks alive in the event loop", registry=registry)
        self.kinds = Gauge("agent_tasks_by_kind", "The same tasks, by where they began and what they wait for", ["kind"], registry=registry)
        self.answer = Histogram("agent_first_sound_seconds", "The caller's last word to the first sound, by the agent's own clock", buckets=SECONDS, registry=registry)
        self.stage = Histogram("agent_stage_seconds", "Time in one stage of a turn", ["stage"], buckets=SECONDS, registry=registry)
        self.voice = Counter("agent_voice_sentences", "Sentences by which voice said them, and why", ["result"], registry=registry)
        self.breaker = Gauge("agent_voice_breaker_open", "1 while the main voice is not asked", registry=registry)
        self.active = Gauge("agent_active_calls", "Calls in progress", registry=registry)
        self.calls = Counter("agent_calls", "Calls by how they ended", ["outcome"], registry=registry)
        self.streams = Counter("agent_stream_errors", "Errors at the end of a stream, by kind", ["kind"], registry=registry)
        self.interrupted = Counter("agent_turns_interrupted", "Turns the caller cut off", registry=registry)
        self.dollars = Counter("agent_cost_dollars", "ESTIMATE from list prices", ["part"], registry=registry)
        self.minutes = Counter("agent_minutes", "Minutes of calls", registry=registry)
        self.loop_late = Gauge("agent_loop_late_seconds", "The latest the event loop woke up, last 5 s", registry=registry)

    # [S18] A total says that something is stuck. The kinds say what.
    def count_tasks(self) -> None:
        tasks = asyncio.all_tasks()
        self.tasks.set(len(tasks))
        self.kinds.clear()
        for kind, n in Count(kind_of(t) for t in tasks).items():
            self.kinds.labels(kind).set(n)

    def turn(self, trace) -> None:
        if trace.answer_ms is not None:
            self.answer.observe(max(0.0, trace.answer_ms / 1000))
        for stage, seconds in stages(trace).items():
            self.stage.labels(stage).observe(seconds)
        if trace.interrupted:
            self.interrupted.inc()


def kind_of(task: asyncio.Task) -> str:
    """The function a task began in, and the last two it waits in. Code names only, never a caller's words."""
    chain, step = [], task.get_coro()
    while step is not None:
        if name := getattr(step, "__qualname__", None):
            chain.append(name.split(".<locals>.")[-1])
        step = getattr(step, "cr_await", None)
    return " > ".join(dict.fromkeys(chain[:1] + chain[-3:]))


def stages(trace) -> dict[str, float]:
    """Seconds per stage. A moment that never came gives no number."""
    pairs = {"end of turn": (trace.t_speech_end, trace.t_eot_decision), "speech to text": (trace.t_vad_stop, trace.t_stt_final),
             "voice": (trace.t_first_sentence, trace.t_tts_first_audio), "to the phone": (max(trace.t_tts_first_audio, trace.t_eot_decision), trace.t_playback_start)}
    return {name: b - a for name, (a, b) in pairs.items() if a and b and b >= a}
