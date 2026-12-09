"""Publish a pair of LSL outlets on a dedicated, bounded worker."""

import math
import time
import uuid
from dataclasses import dataclass, replace
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from typing import Callable, Literal

from .acquisition import SpikeBatch
from .protocols import STRATEGIES, SpikeFormat

METADATA_FIELDS = ("window_index", "start_timestamp", "end_timestamp", "raw_total_count")


def acquisition_clock() -> Callable[[], float]:
    """Let the local preview run even on a host missing liblsl."""
    try:
        from pylsl import local_clock
    except (ImportError, RuntimeError, OSError):
        return time.perf_counter
    return local_clock


def choose_name(requested: str, simulated: bool, *, fixed_source_id: str = "") -> str:
    from pylsl import resolve_streams

    streams = resolve_streams(wait_time=0.4)
    if fixed_source_id:
        pair_ids = {fixed_source_id, fixed_source_id + "_metadata"}
        for info in streams:
            if info.source_id() in pair_ids:
                raise ValueError(f"LSL Source ID 已被占用：{info.source_id()}")
    occupied = {info.name() for info in streams}
    names = (requested, requested + ("_viewer" if simulated else "_pipe"))
    for name in (*names, names[-1] + "_" + uuid.uuid4().hex[:8]):
        if name not in occupied and name + "_metadata" not in occupied:
            return name
    raise RuntimeError("Unable to select an unused LSL stream name")


class OutletPair:
    def __init__(self, name: str, source_id: str, format: SpikeFormat, simulated: bool):
        from pylsl import StreamInfo, StreamOutlet

        self.strategy = STRATEGIES[format.protocol]
        rate = 1000 / format.window_ms
        count_info = StreamInfo(name, "SpikeCounts", len(format.channel_ids), rate, "double64", source_id)
        metadata_id = source_id + "_metadata"
        field_count = len(METADATA_FIELDS) + len(self.strategy.lsl_fields)
        metadata_info = StreamInfo(name + "_metadata", "SpikeCountMetadata", field_count, rate, "double64", metadata_id)
        common = {
            "transport": "named_pipe",
            "window_ms": format.window_ms,
            "timerate_hz": 1_000_000,
            "window_timestamp_basis": "host_receive_microseconds",
            "channel_count": len(format.channel_ids),
            "channel_ids": ",".join(map(str, format.channel_ids)),
            "num_channels_total": format.total_channels,
            "channel_group": format.channel_group,
            "wire_channel_ids": ",".join(map(str, format.wire_channel_ids)),
            "profile_id": format.profile_id,
            "profile_sha256": format.profile_sha256,
            "channel_mapping_generation": format.mapping_generation,
            "is_simulated": int(simulated),
            **self.strategy.describe_lsl(format),
        }
        for info in (count_info, metadata_info):
            for key, value in common.items():
                info.desc().append_child_value(key, str(value))
        for key, value in {
            "counts_dtype": "double64", "metadata_name": name + "_metadata",
            "metadata_source_id": metadata_id, "metadata_type": "SpikeCountMetadata",
        }.items():
            count_info.desc().append_child_value(key, value)
        for key, value in {
            "counts_name": name, "counts_type": "SpikeCounts", "counts_source_id": source_id,
        }.items():
            metadata_info.desc().append_child_value(key, value)
        channels = count_info.desc().append_child("channels")
        for index, channel_id in enumerate(format.channel_ids):
            channel = channels.append_child("channel")
            channel.append_child_value("label", f"electrode_{channel_id}")
            channel.append_child_value("index", str(index))
            channel.append_child_value("type", "spike_count")
            channel.append_child_value("unit", "count")
        channels = metadata_info.desc().append_child("channels")
        for index, field in enumerate(METADATA_FIELDS):
            channel = channels.append_child("channel")
            channel.append_child_value("label", field)
            channel.append_child_value("index", str(index))
        for index, field in enumerate(self.strategy.lsl_fields, start=len(METADATA_FIELDS)):
            channel = channels.append_child("channel")
            channel.append_child_value("label", field.name)
            channel.append_child_value("index", str(index))
            channel.append_child_value("unit", field.unit)
            channel.append_child_value("type", field.type)
        self.counts = StreamOutlet(count_info)
        self.metadata = StreamOutlet(metadata_info)

    def push(self, counts, index: int, start: float, end: int, stamp: float, device_time: int) -> None:
        metadata = [float(index), float(start), float(end), float(counts.sum(dtype="uint64"))]
        metadata.extend(self.strategy.lsl_values(device_time))
        self.metadata.push_sample(metadata, stamp)
        self.counts.push_sample(counts.astype("float64").tolist(), stamp)


@dataclass(frozen=True)
class RelayStatus:
    state: Literal["waiting", "publishing", "stopped", "error"] = "waiting"
    name: str = ""
    source_id: str = ""
    windows: int = 0
    error: str = ""


class RelayWorker:
    def __init__(
        self,
        name: str,
        *,
        source_id: str | None = None,
        fixed_source_id: str = "",
        simulated: bool = False,
        capacity: int = 256,
        on_failure: Callable[[], None] = lambda: None,
        on_outlet: Callable[[RelayStatus], None] = lambda status: None,
    ):
        if not name.strip() or capacity < 1:
            raise ValueError("An LSL name and a positive queue capacity are required")
        self._requested_name = name.strip()
        self._source_id_prefix = source_id or "namedpipe_" + uuid.uuid4().hex
        self._fixed_source_id = fixed_source_id.strip()
        self._simulated = simulated
        self._on_failure = on_failure
        self._on_outlet = on_outlet
        self._queue: Queue[SpikeBatch | None] = Queue(maxsize=capacity)
        self._lock = Lock()
        self._closing = Event()
        self._abort = Event()
        self._status = RelayStatus()
        self._thread = Thread(target=self._run, name="lsl-relay", daemon=True)
        self._thread.start()

    @property
    def status(self) -> RelayStatus:
        with self._lock:
            return self._status

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def offer(self, batch: SpikeBatch | None) -> None:
        """Queue the next batch, or close the current pair after an upstream disconnect."""
        with self._lock:
            if self._closing.is_set():
                return
            try:
                self._queue.put_nowait(batch)
            except Full:
                self._status = replace(self._status, state="error", error="LSL relay queue is full")
                self._closing.set()
                self._abort.set()
            else:
                return
        self._on_failure()

    def finish(self, *, drain: bool) -> None:
        with self._lock:
            self._closing.set()
            if not drain:
                self._abort.set()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        pair = None
        signature = None
        name = ""
        last_stamp = -math.inf
        try:
            while not self._abort.is_set():
                try:
                    batch = self._queue.get(timeout=0.05)
                except Empty:
                    # Check while holding the producer lock. A final offer can land
                    # after get() has timed out and before finish() closes the queue.
                    with self._lock:
                        if self._closing.is_set() and self._queue.empty():
                            break
                    continue
                if self._abort.is_set():
                    break
                if batch is None:
                    pair = signature = None
                    with self._lock:
                        if not self._abort.is_set():
                            self._status = RelayStatus(windows=self._status.windows)
                    continue
                stream_format = batch.spikes.format
                current = (batch.connection_id, stream_format)
                if current != signature:
                    pair = None
                    if not name:
                        name = choose_name(self._requested_name, self._simulated,
                                           fixed_source_id=self._fixed_source_id)
                    if self._abort.is_set():
                        break
                    source_id = self._fixed_source_id or (self._source_id_prefix + "_" + uuid.uuid4().hex)
                    pair = OutletPair(name, source_id, stream_format, self._simulated)
                    signature = current
                    with self._lock:
                        if self._abort.is_set():
                            break
                        self._status = replace(self._status, state="publishing", name=name, source_id=source_id)
                        status = self._status
                    self._on_outlet(status)

                end = round(batch.received.lsl * 1_000_000)
                start = end - stream_format.window_ms * 1000
                for index, counts in enumerate(batch.spikes.counts, start=batch.first_window):
                    if self._abort.is_set():
                        break
                    stamp = max(batch.received.lsl, math.nextafter(last_stamp, math.inf))
                    pair.push(counts, index, start, end, stamp, batch.spikes.device_timestamp)
                    last_stamp = stamp
                    with self._lock:
                        self._status = replace(self._status, windows=self._status.windows + 1)
        except Exception as exc:
            with self._lock:
                already_failed = self._status.state == "error"
                if not already_failed:
                    self._status = replace(self._status, state="error", error=str(exc) or type(exc).__name__)
                self._closing.set()
                self._abort.set()
            if not already_failed:
                self._on_failure()
        finally:
            # All outlet references are owned and released on this thread.
            pair = None
            while not self._queue.empty():
                self._queue.get_nowait()
            with self._lock:
                if self._status.state != "error":
                    self._status = replace(self._status, state="stopped")
