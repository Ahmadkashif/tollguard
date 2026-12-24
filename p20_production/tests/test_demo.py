"""The demo's own parts: the recorder and the printed thief. No containers."""
import json
import threading
import time

import numpy as np

from p20_production import demo
from p20_production.load.one_call import Ear, save


class Leg:
    def stereo(self):
        return np.zeros((8000, 2), dtype=np.int16)


def test_the_ear_keeps_the_phone_and_passes_events_on(tmp_path):
    seen, leg = [], Leg()
    ear = Ear(show=False, then=lambda *event: seen.append(event))
    ear(leg, "speaking", "greeting")
    save(ear.leg, tmp_path / "a.wav")
    assert seen == [(leg, "speaking", "greeting")] and (tmp_path / "a.wav").stat().st_size > 30_000


def test_the_demo_prints_the_thief_and_not_the_customers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(demo, "OUTPUT_DIR", tmp_path)
    events = [{"at": 10.0, "kind": "login", "account": "1001", "source": "10.0.0.1"}, {"at": 12.0, "kind": "call", "account": "2002", "source": "127.0.0.12", "call": "x"},
              {"at": 80.0, "kind": "blocked", "what": "account 2002"}]
    (tmp_path / demo.EVENTS).write_text("\n".join(map(json.dumps, events)) + '\n{"at": 81')       # the last line is only half written
    stop = threading.Event()
    thread = threading.Thread(target=demo._follow, args=(stop,))
    thread.start()
    time.sleep(0.3)
    stop.set()
    thread.join()
    out = capsys.readouterr().out
    assert "1001" not in out and "2.0 s  call     2002" in out and "70.0 s  blocked  account 2002" in out
