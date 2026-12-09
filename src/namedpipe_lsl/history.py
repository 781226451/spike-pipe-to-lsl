"""A bounded, thread-safe history for the local heatmap."""

import math
from dataclasses import dataclass
from threading import Lock

import numpy as np
from numpy.typing import NDArray

from .acquisition import SpikeBatch
from .protocols import SpikeFormat


@dataclass(frozen=True)
class History:
    revision: int
    format: SpikeFormat
    capacity: int
    counts: NDArray[np.uint32]


class SpikeHistory:
    def __init__(self, seconds: float = 5, max_bytes: int = 16 * 1024 * 1024):
        self.seconds = seconds
        self.max_bytes = max_bytes
        self._lock = Lock()
        self._format = None
        self._connection_id = 0
        self._data = None
        self._position = self._size = self._revision = 0

    def append(self, batch: SpikeBatch) -> None:
        format = batch.spikes.format
        rows = batch.spikes.counts
        with self._lock:
            if format != self._format or batch.connection_id != self._connection_id:
                row_bytes = rows.dtype.itemsize * len(format.channel_ids)
                capacity = min(math.ceil(self.seconds * 1000 / format.window_ms), max(1, self.max_bytes // row_bytes))
                self._data = np.empty((capacity, len(format.channel_ids)), dtype=np.uint32)
                self._format, self._connection_id = format, batch.connection_id
                self._position = self._size = 0
            capacity = len(self._data)
            rows = rows[-capacity:]
            first_write = min(len(rows), capacity - self._position)
            self._data[self._position:self._position + first_write] = rows[:first_write]
            self._data[:len(rows) - first_write] = rows[first_write:]
            self._position = (self._position + len(rows)) % capacity
            self._size = min(self._size + len(rows), capacity)
            self._revision += 1

    def snapshot(self, after_revision: int) -> History | None:
        with self._lock:
            if self._data is None or self._revision == after_revision:
                return None
            capacity = len(self._data)
            if self._size == capacity:
                counts = np.concatenate((self._data[self._position:], self._data[:self._position]))
            else:
                counts = self._data[:self._size].copy()
            return History(self._revision, self._format, capacity, counts)
