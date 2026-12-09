"""Interruptible reads from a local Windows pipe or POSIX FIFO."""

import os
import re
import stat
import sys
from pathlib import Path


def default_pipe_name() -> str:
    default = r"\\.\pipe\AIT.NeuralinsightCLI.Spikes" if sys.platform == "win32" else "/tmp/pipe_process_decoder"
    return os.environ.get("CURSORTASKS_PIPE_NAME", default)


def normalize_pipe_name(name: str) -> str:
    if not name.strip():
        raise ValueError("A pipe name is required")
    if sys.platform != "win32":
        return str(Path(name).expanduser().absolute())
    parts = re.split(r"\\+", name.lstrip("\\"))
    if len(parts) != 3 or parts[:2] != [".", "pipe"] or not parts[2]:
        raise ValueError(r"Use a local Windows named pipe such as \\.\pipe\name")
    return "\\\\.\\pipe\\" + parts[2]


class PipeClient:
    def __init__(self, name: str, *, read_only: bool):
        self.name = normalize_pipe_name(name)
        self.read_only = read_only
        self.handle = None
        self.received = False

    def open(self) -> None:
        if sys.platform != "win32":
            if not stat.S_ISFIFO(os.stat(self.name).st_mode):
                raise ValueError(f"Expected a FIFO at {self.name}")
            self.handle = os.open(self.name, os.O_RDONLY | os.O_NONBLOCK)
            return

        import pywintypes
        import win32file
        import win32pipe

        flags = win32file.GENERIC_READ
        if not self.read_only:
            flags |= win32file.GENERIC_WRITE
        try:
            self.handle = win32file.CreateFile(self.name, flags, 0, None, win32file.OPEN_EXISTING, 0, None)
            if not self.read_only:
                win32pipe.SetNamedPipeHandleState(
                    self.handle, win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT, None, None
                )
        except pywintypes.error as exc:
            self.close()
            raise OSError(f"Opening {self.name}: {exc.strerror} (Windows error {exc.winerror})") from exc

    def read(self) -> bytes | None:
        """Return bytes, None while idle, or an empty bytes object on disconnect."""
        if sys.platform != "win32":
            try:
                chunk = os.read(self.handle, 65536)
            except BlockingIOError:
                return None
            self.received = self.received or bool(chunk)
            return chunk if self.received else None

        import pywintypes
        import win32file
        import win32pipe

        try:
            _, available, _ = win32pipe.PeekNamedPipe(self.handle, 0)
            if not available:
                return None
            _, chunk = win32file.ReadFile(self.handle, min(available, 65536))
        except pywintypes.error as exc:
            if exc.winerror in (109, 232, 233):
                return b""
            raise OSError(f"Reading {self.name}: {exc.strerror} (Windows error {exc.winerror})") from exc
        return chunk

    def close(self) -> None:
        handle, self.handle = self.handle, None
        if handle is not None:
            if sys.platform == "win32":
                handle.Close()
            else:
                os.close(handle)
