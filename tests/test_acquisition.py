from collections import deque
from threading import Event

import pytest

from namedpipe_lsl import acquisition
from namedpipe_lsl.acquisition import AcquisitionConfig, run_acquisition
from namedpipe_lsl.protocols import LENGTH, MessageFramer, ProtocolError, decode, message_class


def cli_payload(version=2):
    return message_class("cli")(
        schema_version=version, mode=1, sample_format=1, samples_per_channel=1,
        channels=[510 + (version == 1), 0 + (version == 1), 25 + (version == 1)],
        samples=bytes((128, 255, 1)), device_timestamp_100us=200,
    ).SerializeToString()


def frame(payload):
    return LENGTH.pack(len(payload)) + payload


@pytest.mark.parametrize("version", (1, 2))
def test_cli_channel_mapping_and_unsigned_counts(version):
    spikes = decode(cli_payload(version), "cli", 20)
    assert spikes.format.channel_ids == (511, 1, 26)
    assert spikes.counts.tolist() == [[128, 255, 1]]
    assert not spikes.counts.flags.writeable
    assert spikes.device_timestamp == 200


def test_motorbci_independent_wire_fixture():
    payload = bytes.fromhex("20045216080322120814100320032a08018001ffffffff0f3014")
    spikes = decode(payload, "motorbci", 10)
    assert spikes.counts.tolist() == [[1, 128, 4294967295]]
    assert spikes.format.window_ms == 20
    assert spikes.format.channel_ids == (1, 2, 3)
    assert decode(message_class("motorbci")(type=3).SerializeToString(), "motorbci", 20) is None


def test_framer_carries_partial_header_and_payload():
    wire = frame(b"first") + frame(b"second")
    framer = MessageFramer(10)
    assert list(framer.feed(wire[:2])) == []
    assert list(framer.feed(wire[2:6])) == []
    assert list(framer.feed(wire[6:])) == [b"first", b"second"]
    with pytest.raises(ProtocolError, match="Invalid payload length"):
        list(framer.feed(LENGTH.pack(11)))


def stub_pipe(monkeypatch, *sessions):
    connections = deque(sessions)
    closed = []

    class Stub:
        def __init__(self, name, *, read_only):
            assert read_only

        def open(self):
            self.chunks = iter(connections.popleft())

        def read(self):
            return next(self.chunks)

        def close(self):
            closed.append(True)

    monkeypatch.setattr(acquisition, "PipeClient", Stub)
    return closed


def test_cli_reconnect_discards_partial_frame_and_keeps_window_index(monkeypatch):
    wire = frame(cli_payload())
    closed = stub_pipe(monkeypatch, [wire + wire[:3], b""], [wire[:2], wire[2:]])
    events, batches = [], []
    config = AcquisitionConfig(r"\\.\pipe\test", "cli", reconnect_delay=0.01, max_windows=2)
    assert run_acquisition(config, Event(), batches.append, clock=lambda: 42, on_status=events.append) == 2
    assert [(b.first_window, b.connection_id) for b in batches] == [(0, 1), (1, 2)]
    assert all(batch.received.lsl == 42 for batch in batches)
    assert any(event.state == "reconnecting" and event.partial_bytes == 3 for event in events)
    assert len(closed) == 2


def test_output_oserror_is_not_retried_as_pipe_failure(monkeypatch):
    wire = frame(cli_payload())
    closed = stub_pipe(monkeypatch, [wire])
    config = AcquisitionConfig(r"\\.\pipe\test", "cli", max_windows=1)

    def failed_output(batch):
        raise OSError("output failed")

    with pytest.raises(OSError, match="output failed"):
        run_acquisition(config, Event(), failed_output, clock=lambda: 42)
    assert len(closed) == 1
