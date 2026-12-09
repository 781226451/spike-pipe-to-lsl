"""Run one acquisition, independently of the GUI and the LSL publisher."""

import math
import time
from dataclasses import dataclass
from threading import Event
from typing import Callable, Literal

from .protocols import STRATEGIES, DecodedSpikes, MessageFramer, Protocol, ProtocolError, select_protocol
from .transport import PipeClient, normalize_pipe_name


@dataclass(frozen=True)
class AcquisitionConfig:
    pipe_name: str
    protocol: Protocol | Literal["auto"] = "auto"
    cli_bin_ms: float = 20
    reconnect_delay: float = 1
    max_message_bytes: int = 16 * 1024 * 1024
    duration: float = 0
    max_windows: int = 0
    simulated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "pipe_name", normalize_pipe_name(self.pipe_name))
        if self.protocol != "auto" and self.protocol not in STRATEGIES:
            raise ValueError("Unknown pipe protocol")
        if not 0 < self.cli_bin_ms <= 60000:
            raise ValueError("CLI window must be in (0, 60000] ms")
        if (not math.isfinite(self.duration) or self.duration < 0
                or not math.isfinite(self.reconnect_delay) or self.reconnect_delay < 0.01):
            raise ValueError("Invalid duration or reconnect delay")
        if self.max_message_bytes < 1 or self.max_windows < 0:
            raise ValueError("Invalid message or window limit")

    @property
    def selected_protocol(self) -> Protocol:
        if self.simulated:
            return "motorbci"
        if self.protocol != "auto":
            return self.protocol
        return select_protocol(self.pipe_name)


@dataclass(frozen=True)
class ReceiveClock:
    lsl: float
    unix_ns: int
    perf_ns: int


@dataclass(frozen=True)
class SpikeBatch:
    spikes: DecodedSpikes
    received: ReceiveClock
    first_window: int
    connection_id: int


@dataclass(frozen=True)
class AcquisitionStatus:
    state: Literal["waiting", "connected", "reconnecting", "warning"]
    message: str
    connection_id: int
    partial_bytes: int = 0


def run_acquisition(
    config: AcquisitionConfig,
    stop: Event,
    on_batch: Callable[[SpikeBatch], None],
    *,
    clock: Callable[[], float],
    on_status: Callable[[AcquisitionStatus], None] = lambda status: None,
    on_frame: Callable[[bytes, ReceiveClock], None] = lambda payload, received: None,
) -> int:
    """Publish decoded batches in read order. Only transport errors trigger reconnect."""
    strategy = STRATEGIES[config.selected_protocol]
    size_limit = min(config.max_message_bytes, strategy.max_payload or config.max_message_bytes)
    end = time.monotonic() + config.duration if config.duration else math.inf
    windows = connection_id = 0
    client = None

    def wait(seconds: float) -> None:
        stop.wait(min(seconds, max(0, end - time.monotonic())))

    try:
        while not stop.is_set() and time.monotonic() < end:
            if client is None:
                candidate = PipeClient(config.pipe_name, read_only=strategy.read_only)
                try:
                    candidate.open()
                except OSError as exc:
                    candidate.close()
                    on_status(AcquisitionStatus("waiting", str(exc), connection_id))
                    wait(config.reconnect_delay)
                    continue
                client = candidate
                connection_id += 1
                framer = MessageFramer(size_limit)
                previous_device_time = None
                on_status(AcquisitionStatus("connected", config.pipe_name, connection_id))
            try:
                chunk = client.read()
                if chunk == b"":
                    raise ConnectionError("Upstream pipe closed")
            except OSError as exc:
                partial = len(framer.buffer)
                if partial and not strategy.discard_partial_frame:
                    raise ProtocolError(f"{strategy.label} pipe closed with {partial} bytes of an incomplete frame") from exc
                client.close()
                client = None
                on_status(AcquisitionStatus("reconnecting", str(exc), connection_id, partial))
                wait(config.reconnect_delay)
                continue
            if chunk is None:
                wait(0.005)
                continue
            received = ReceiveClock(clock(), time.time_ns(), time.perf_counter_ns())
            for payload in framer.feed(chunk):
                if stop.is_set() or time.monotonic() >= end:
                    return windows
                on_frame(payload, received)
                spikes = strategy.decode(payload, config.cli_bin_ms)
                if spikes is None:
                    continue
                if previous_device_time is not None and spikes.device_timestamp < previous_device_time:
                    on_status(AcquisitionStatus("warning", "Upstream device timestamp moved backwards", connection_id))
                previous_device_time = spikes.device_timestamp
                if config.max_windows:
                    remaining = config.max_windows - windows
                    spikes = DecodedSpikes(spikes.format, spikes.counts[:remaining],
                                           spikes.device_timestamp, spikes.diagnostics)
                on_batch(SpikeBatch(spikes, received, windows, connection_id))
                windows += len(spikes.counts)
                if config.max_windows and windows >= config.max_windows:
                    return windows
        return windows
    finally:
        if client is not None:
            client.close()
