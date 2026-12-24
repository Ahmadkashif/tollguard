"""The backup voice: espeak-ng in its own small process. Robotic, and there at once.

What it is: a child process that reads a line of text and writes 16 kHz
sound, and `BackupVoice`, which talks to it from the event loop.
Why it exists in a voice agent: a backup must not share the failure. The main
voice uses the same espeak library inside the agent for its phonemes, and that
library is not safe to use from two threads. So this one lives alone.
"""
from __future__ import annotations

import asyncio
import ctypes
import struct
import sys

WORDS_PER_MINUTE = 160
SAMPLE_RATE_HZ = 16_000
RETRIEVAL, UTF8, RATE = 1, 1, 1             # espeak's own constants
SYNTH_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)


class _Espeak:
    def __init__(self):
        import espeakng_loader
        self.library = ctypes.CDLL(espeakng_loader.get_library_path())
        self.rate_hz = self.library.espeak_Initialize(RETRIEVAL, 0, espeakng_loader.get_data_path().encode(), 0)
        if self.rate_hz < 0:
            raise RuntimeError("espeak-ng did not start")
        self.library.espeak_SetVoiceByName(b"en-us")
        self.library.espeak_SetParameter(RATE, WORDS_PER_MINUTE, 0)
        self.parts: list[bytes] = []
        self.callback = SYNTH_CALLBACK(self._sound)         # kept, or Python frees it while C still uses it
        self.library.espeak_SetSynthCallback(self.callback)

    def _sound(self, samples, count, _events) -> int:
        if samples and count > 0:
            self.parts.append(ctypes.string_at(samples, count * 2))
        return 0

    def speak(self, text: str) -> bytes:
        import numpy as np
        import soxr
        self.parts.clear()
        body = text.encode()
        self.library.espeak_Synth(ctypes.c_char_p(body), len(body) + 1, 0, 1, 0, UTF8, None, None)
        self.library.espeak_Synchronize()
        audio = np.frombuffer(b"".join(self.parts), dtype="<i2")
        return soxr.resample(audio, self.rate_hz, SAMPLE_RATE_HZ).astype("<i2").tobytes()


class BackupVoice:
    """speak() like the main voice. One sentence at a time, in order."""

    def __init__(self):
        self.process, self.turn = None, asyncio.Lock()

    async def start(self) -> None:
        self.process = await asyncio.create_subprocess_exec(sys.executable, "-m", __name__, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        await self.speak("Ready.")                          # the first one is slower: do it before a call needs it

    async def speak(self, text: str) -> bytes:
        # Shielded, so a cancelled caller can't leave half an answer in the pipe for the next one.
        return await asyncio.shield(self._ask(text))

    async def _ask(self, text: str) -> bytes:
        async with self.turn:
            self.process.stdin.write(" ".join(text.split()).encode() + b"\n")
            size = struct.unpack("<I", await self.process.stdout.readexactly(4))[0]
            return await self.process.stdout.readexactly(size)

    async def stop(self) -> None:
        if self.process and self.process.returncode is None:
            self.process.stdin.close()
            await self.process.wait()


def main() -> None:
    voice, out = _Espeak(), sys.stdout.buffer
    for line in sys.stdin:
        pcm = voice.speak(line.strip())
        out.write(struct.pack("<I", len(pcm)) + pcm)
        out.flush()


if __name__ == "__main__":
    main()
