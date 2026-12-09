from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from namedpipe_lsl import lsl_output
from namedpipe_lsl.acquisition import ReceiveClock, SpikeBatch
from namedpipe_lsl.protocols import DecodedSpikes, SpikeFormat


def sample(*, connection=1, index=0) -> SpikeBatch:
    format = SpikeFormat("cli", (511, 1), 20, 1024, wire_channel_ids=(511, 1))
    decoded = DecodedSpikes(format, np.array([[255, 128], [2, 3]], dtype=np.uint32), 600, {})
    return SpikeBatch(decoded, ReceiveClock(25.0, 123, 456), index, connection)


@pytest.mark.parametrize("fixed_source_id", ("", "spike-input-1"))
def test_worker_drains_in_order_and_rebuilds_pair(monkeypatch, fixed_source_id):
    monkeypatch.setattr(lsl_output, "choose_name", lambda name, simulated, **kwargs: name)
    outs = []

    class Pair:
        def __init__(self, name, source_id, format, simulated):
            self.samples = []
            outs.append((source_id, format.channel_ids, self.samples))

        def push(self, counts, index, start, end, stamp, device_time):
            self.samples.append((counts.tolist(), index, start, end, stamp, device_time))

    monkeypatch.setattr(lsl_output, "OutletPair", Pair)
    relay = lsl_output.RelayWorker("test_counts", fixed_source_id=fixed_source_id)
    relay.offer(sample())
    relay.offer(None)
    batch = sample(connection=2, index=2)
    relay.offer(replace(batch, spikes=replace(batch.spikes,
                                             format=replace(batch.spikes.format, channel_ids=(1, 511)))))
    relay.finish(drain=True)
    relay.join(2)
    assert not relay.alive
    assert relay.status.state == "stopped"
    assert relay.status.windows == 4
    if fixed_source_id:
        assert outs[0][0] == outs[1][0] == fixed_source_id
    else:
        assert outs[0][0] != outs[1][0]
    assert [out[1] for out in outs] == [(511, 1), (1, 511)]
    windows = outs[0][2] + outs[1][2]
    assert windows[0] == ([255, 128], 0, 24980000, 25000000, 25.0, 600)
    assert [sample[1] for sample in windows] == [0, 1, 2, 3]
    assert all(a[4] < b[4] for a, b in zip(windows, windows[1:]))


def test_worker_reports_overflow_without_blocking_acquisition(monkeypatch):
    entered = Event()
    release = Event()
    failed = Event()

    def slow_name(name, simulated, **kwargs):
        entered.set()
        assert release.wait(2)
        return name

    monkeypatch.setattr(lsl_output, "choose_name", slow_name)
    relay = lsl_output.RelayWorker("test_counts", capacity=1, on_failure=failed.set)
    try:
        relay.offer(sample())
        assert entered.wait(2)
        relay.offer(sample(index=2))
        relay.offer(sample(index=4))
        assert failed.is_set()
        assert relay.status.error == "LSL relay queue is full"
    finally:
        release.set()
        relay.finish(drain=False)
        relay.join(2)
    assert not relay.alive


def test_worker_stops_after_push_failure(monkeypatch):
    monkeypatch.setattr(lsl_output, "choose_name", lambda name, simulated, **kwargs: name)
    failed = Event()

    class Pair:
        def __init__(self, *args):
            pass

        def push(self, *args):
            raise OSError("push failed")

    monkeypatch.setattr(lsl_output, "OutletPair", Pair)
    relay = lsl_output.RelayWorker("test_counts", on_failure=failed.set)
    relay.offer(sample())
    assert failed.wait(2)
    relay.join(2)
    assert relay.status.error == "push failed"
    assert relay.status.windows == 0


@pytest.mark.parametrize("occupied_id", ("spike-input-1", "spike-input-1_metadata"))
def test_rejects_fixed_source_id_conflicts(monkeypatch, occupied_id):
    import pylsl

    stream = SimpleNamespace(name=lambda: "other-stream", source_id=lambda: occupied_id)
    monkeypatch.setattr(pylsl, "resolve_streams", lambda **kwargs: [stream])
    with pytest.raises(ValueError, match=occupied_id):
        lsl_output.choose_name("test_counts", simulated=False, fixed_source_id="spike-input-1")
