"""One trace per call: conversation, then turns, then the stages of each turn.

What it is: OpenTelemetry spans written after a turn is over, from the same
clock marks as the metrics, and sent to Jaeger on the inside network.
Why it exists in a voice agent: a dashboard says that calls are slow. A trace
says which stage of which turn. No name, number or spoken word goes in: a
trace is read by people who must not see a patient.
"""
from __future__ import annotations

import time

from opentelemetry import trace as otel
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider

NAMES = {"end of turn": "turn_detection", "speech to text": "stt", "voice": "tts", "to the phone": "playback"}


def _ns(monotonic: float) -> int:
    return int((time.time() - time.monotonic() + monotonic) * 1e9)


def provider(endpoint: str | None, worker: str, processor=None) -> TracerProvider:
    made = TracerProvider(resource=Resource.create({"service.name": "tollguard-agent", "service.instance.id": worker}))
    if processor:
        made.add_span_processor(processor)
    elif endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        made.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=2)))
    return made


# [S14] conversation > turn > stt, tts, playback. The names follow Pipecat's.
class CallTrace:
    def __init__(self, tracer: otel.Tracer, call_id: str):
        self.tracer, self.root = tracer, tracer.start_span("conversation", attributes={"conversation.id": call_id, "conversation.type": "voice"})
        self.inside = otel.set_span_in_context(self.root)

    def turn(self, trace) -> None:
        begin, end = trace.t_speech_end or trace.t_vad_stop, time.monotonic()
        span = self.tracer.start_span("turn", self.inside, start_time=_ns(begin), attributes={
            "turn.number": trace.turn, "turn.duration_seconds": round(end - begin, 3), "turn.was_interrupted": trace.interrupted,
            "turn.step": trace.step, "turn.wasted_starts": trace.wasted_starts})
        if trace.answer_ms is not None:
            span.set_attribute("turn.first_sound_seconds", round(trace.answer_ms / 1000, 3))
        self._stages(trace, otel.set_span_in_context(span))
        span.end(_ns(end))

    def _stages(self, trace, inside) -> None:
        moments = {"end of turn": (trace.t_speech_end, trace.t_eot_decision), "speech to text": (trace.t_vad_stop, trace.t_stt_final),
                   "voice": (trace.t_first_sentence, trace.t_tts_first_audio), "to the phone": (max(trace.t_tts_first_audio, trace.t_eot_decision), trace.t_playback_start)}
        for name, (a, b) in moments.items():
            if a and b and b >= a:
                self.tracer.start_span(NAMES[name], inside, start_time=_ns(a)).end(_ns(b))

    def transfer(self, clock) -> None:
        if clock.ringing:
            span = self.tracer.start_span("warm_transfer", self.inside, start_time=_ns(clock.ringing), attributes={"transfer.outcome": clock.outcome})
            span.end(_ns(clock.connected or time.monotonic()))

    def end(self, outcome: str) -> None:
        self.root.set_attribute("conversation.outcome", outcome)
        self.root.end()
