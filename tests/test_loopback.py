"""Exercise wire data through an actual OS pipe and two real LSL inlets."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest

from namedpipe_lsl.acquisition import AcquisitionConfig, run_acquisition
from namedpipe_lsl.lsl_output import RelayWorker
from namedpipe_lsl.simulator import serve, simulation_name


@pytest.mark.skipif(os.getenv("NAMEDPIPE_LSL_TEST_NETWORK") != "1",
                    reason="set NAMEDPIPE_LSL_TEST_NETWORK=1 to enable local LSL discovery")
@pytest.mark.parametrize(("protocol", "description", "extra_labels"), (
    ("cli", "ImplantDecoderFrame_v2", ["device_timestamp_100us"]),
    ("motorbci", "motorbci_DataMessage_v1", []),
))
def test_wire_to_two_actual_lsl_inlets(protocol, description, extra_labels):
    import pylsl

    stop = Event()
    pipe_name = simulation_name(protocol)
    config = AcquisitionConfig(pipe_name, "auto", reconnect_delay=0.05)
    assert config.selected_protocol == protocol
    name = "test_namedpipe_" + uuid4().hex
    fixed_source_id = "test_source_" + uuid4().hex if protocol == "cli" else ""
    relay = RelayWorker(name, fixed_source_id=fixed_source_id, on_failure=stop.set)
    pool = ThreadPoolExecutor(max_workers=2)
    simulator_task = pool.submit(serve, pipe_name, stop, protocol)
    acquisition_task = pool.submit(run_acquisition, config, stop, relay.offer, clock=pylsl.local_clock)
    inlets = []
    try:
        deadline = time.monotonic() + 6
        while not relay.status.source_id and not stop.is_set() and time.monotonic() < deadline:
            for task in (acquisition_task, simulator_task):
                if task.done():
                    task.result()
                    pytest.fail("A pipe worker stopped before publishing")
            time.sleep(0.02)
        source_id = relay.status.source_id
        assert source_id, relay.status.error
        if fixed_source_id:
            assert source_id == fixed_source_id

        for stream_id in (source_id, source_id + "_metadata"):
            streams = pylsl.resolve_byprop("source_id", stream_id, timeout=4)
            assert len(streams) == 1, f"Did not discover {stream_id}"
            inlet = pylsl.StreamInlet(streams[0], recover=False)
            inlets.append(inlet)
            inlet.open_stream(timeout=3)
        counts, metadata = inlets
        count_info = counts.info()
        meta_info = metadata.info()
        assert count_info.channel_format() == pylsl.cf_double64
        assert count_info.name() == name
        assert count_info.desc().child_value("metadata_source_id") == source_id + "_metadata"
        assert count_info.desc().child_value("protocol") == description
        assert meta_info.type() == "SpikeCountMetadata"
        assert meta_info.channel_count() == 4 + len(extra_labels)
        field = meta_info.desc().child("channels").child("channel")
        labels = []
        while not field.empty():
            labels.append(field.child_value("label"))
            field = field.next_sibling("channel")
        assert labels == ["window_index", "start_timestamp", "end_timestamp", "raw_total_count", *extra_labels]

        count_by_stamp, metadata_by_stamp = {}, {}
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            count_samples, count_stamps = counts.pull_chunk(timeout=0.1)
            meta_samples, meta_stamps = metadata.pull_chunk(timeout=0.1)
            count_by_stamp.update(zip(count_stamps, count_samples))
            metadata_by_stamp.update(zip(meta_stamps, meta_samples))
            for stamp in count_by_stamp.keys() & metadata_by_stamp.keys():
                if count_by_stamp[stamp][:2] == [128.0, 255.0]:
                    sample = count_by_stamp[stamp]
                    index, start, end, total, *extra = metadata_by_stamp[stamp]
                    assert len(sample) == 64
                    assert total == sum(sample)
                    assert end - start == 20000
                    assert extra == ([index * 200] if protocol == "cli" else [])
                    return
        pytest.fail(f"No paired wide-count window (received {len(count_by_stamp)} count "
                    f"and {len(metadata_by_stamp)} metadata samples, relay={relay.status})")
    finally:
        for inlet in inlets:
            inlet.close_stream()
        stop.set()
        relay.finish(drain=False)
        pool.shutdown(wait=True)
        relay.join(3)
        acquisition_task.result()
        simulator_task.result()
        assert not relay.alive
