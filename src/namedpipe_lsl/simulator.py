"""Write deterministic synthetic spike counts to an actual local named pipe."""

import errno
import os
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import Event

from .protocols import LENGTH, Protocol, message_class
from .transport import normalize_pipe_name


def simulation_name(protocol: Protocol = "motorbci") -> str:
    prefix = "AIT.NeuralinsightCLI." if protocol == "cli" else ""
    name = prefix + "namedpipe_lsl_sim_" + uuid.uuid4().hex
    if sys.platform == "win32":
        return "\\\\.\\pipe\\" + name
    return str(Path(tempfile.gettempdir()) / name)


def make_frame(index: int, protocol: Protocol, channels: int = 64) -> bytes:
    rows = [[max(0, 16 - abs((channel + index + row) % 48 - 24)) + (channel * 7 + index) % 4
             for channel in range(channels)] for row in range(1 if protocol == "cli" else 2)]
    rows[0][:2] = [128, 255] if index % 50 == 0 else rows[0][:2]
    message = message_class(protocol)()
    if protocol == "cli":
        message.schema_version = 2
        message.mode = message.SPIKES
        message.sample_format = message.UINT8
        message.samples_per_channel = 1
        message.channels.extend(range(channels))
        message.samples = bytes(rows[0])
        message.sequence = index
        message.device_timestamp_100us = index * 200
    else:
        message.type = 4
        message.implant.type = 3
        spikes = message.implant.spikes
        spikes.num_channels = spikes.num_channels_total = channels
        spikes.bin_size = 20
        spikes.timestamp_fpga = index * 20
        for row in rows:
            spikes.spike_data.extend(row)
    payload = message.SerializeToString()
    return LENGTH.pack(len(payload)) + payload


@contextmanager
def windows_writer(name: str, stop: Event, protocol: Protocol):
    import pywintypes
    import win32file
    import win32pipe

    access = win32pipe.PIPE_ACCESS_OUTBOUND if protocol == "cli" else win32pipe.PIPE_ACCESS_DUPLEX
    handle = win32pipe.CreateNamedPipe(
        name, access | 0x00080000,  # FILE_FLAG_FIRST_PIPE_INSTANCE
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_NOWAIT, 1, 65536, 65536, 0, None,
    )
    try:
        while not stop.is_set():
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error as exc:
                if exc.winerror == 536:  # ERROR_PIPE_LISTENING
                    stop.wait(0.01)
                    continue
                if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                    raise
            break

        def write(data: bytes) -> int:
            try:
                _, count = win32file.WriteFile(handle, data)
            except pywintypes.error as exc:
                if exc.winerror in (109, 232, 233):
                    raise BrokenPipeError("Simulation reader disconnected") from exc
                raise
            return count

        yield write
    finally:
        handle.Close()


@contextmanager
def fifo_writer(name: str, stop: Event, protocol: Protocol):
    handle = None
    try:
        while not stop.is_set():
            try:
                handle = os.open(name, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError as exc:
                if exc.errno != errno.ENXIO:
                    raise
                stop.wait(0.01)

        def write(data: bytes) -> int:
            try:
                return os.write(handle, data)
            except BlockingIOError:
                return 0

        yield write
    finally:
        if handle is not None:
            os.close(handle)


def serve(name: str, stop: Event, protocol: Protocol = "motorbci") -> None:
    name = normalize_pipe_name(name)
    windows = sys.platform == "win32"
    writer = windows_writer if windows else fifo_writer
    if not windows:
        os.mkfifo(name, 0o600)
    index = 0
    stride = 1 if protocol == "cli" else 2
    try:
        while not stop.is_set():
            try:
                with writer(name, stop, protocol) as write:
                    while not stop.is_set():
                        frame = make_frame(index, protocol)
                        for part in (frame[:2], frame[2:9], frame[9:]):
                            while part and not stop.is_set():
                                written = write(part)
                                part = part[written:]
                                if not written:
                                    stop.wait(0.005)
                        index += stride
                        stop.wait(0.02 * stride)
            except BrokenPipeError:
                # A fresh connection always starts at the next complete frame.
                stop.wait(0.01)
    finally:
        if not windows:
            Path(name).unlink(missing_ok=True)
