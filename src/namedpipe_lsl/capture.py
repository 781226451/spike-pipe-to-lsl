"""Optional JSONL diagnostics for framing, payloads and decoded spike windows."""

import json
from datetime import datetime
from pathlib import Path
from typing import Callable

from .acquisition import AcquisitionConfig, AcquisitionStatus, ReceiveClock, SpikeBatch


class Capture:
    def __init__(self, path: str, config: AcquisitionConfig, on_error: Callable[[str], None]):
        self.file = None
        self.path = None
        self.config = config
        self.on_error = on_error
        self.messages = self.windows = 0
        if path:
            self.path = (Path("recordings/namedpipe") / datetime.now().strftime("pipe_%Y%m%d_%H%M%S_%f.jsonl")
                         if path == "auto" else Path(path))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.file = self.path.open("x", encoding="utf-8", buffering=1)
            except OSError as exc:
                self.on_error(f"Cannot open capture {self.path}: {exc}")
                self.path = None

    def _write(self, kind: str, **fields) -> None:
        if self.file is not None:
            try:
                self.file.write(json.dumps({"kind": kind, **fields}) + "\n")
            except OSError as exc:
                self.on_error(f"Capture stopped: {exc}")
                self._close_file()

    def status(self, status: AcquisitionStatus) -> None:
        if status.state == "connected":
            self._write("session", pipe_name=self.config.pipe_name, protocol=self.config.selected_protocol,
                        cli_bin_ms=self.config.cli_bin_ms, connection_id=status.connection_id)
        if status.partial_bytes:
            self._write("discarded_partial_frame", bytes=status.partial_bytes, connection_id=status.connection_id)

    def frame(self, payload: bytes, received: ReceiveClock) -> None:
        self.messages += 1
        if self.file is not None:
            self._write("message", payload_hex=payload.hex(), received_lsl_timestamp=received.lsl,
                        host_unix_ns=received.unix_ns, host_perf_counter_ns=received.perf_ns)

    def batch(self, batch: SpikeBatch) -> None:
        self.windows += len(batch.spikes.counts)
        if self.file is None:
            return
        for index, counts in enumerate(batch.spikes.counts):
            self._write("spike", window_index=batch.first_window + index, batch_bin_index=index,
                        channel_ids=batch.spikes.format.channel_ids, counts=counts.tolist(),
                        channel_group=batch.spikes.format.channel_group, timestamp_fpga=batch.spikes.device_timestamp,
                        received_lsl_timestamp=batch.received.lsl, host_unix_ns=batch.received.unix_ns,
                        host_perf_counter_ns=batch.received.perf_ns, **batch.spikes.diagnostics)

    def _close_file(self) -> None:
        file, self.file = self.file, None
        if file is not None:
            try:
                file.close()
            except OSError as exc:
                self.on_error(f"Cannot close capture: {exc}")

    def close(self) -> None:
        self._write("summary", messages=self.messages, spike_windows=self.windows)
        self._close_file()
