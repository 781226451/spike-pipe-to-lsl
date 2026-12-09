"""Coordinate local preview, acquisition, and optional output for the GUI."""

from dataclasses import dataclass, replace
from threading import Event, Lock, Thread

from .acquisition import AcquisitionConfig, AcquisitionStatus, SpikeBatch, run_acquisition
from .capture import Capture
from .history import SpikeHistory
from .lsl_output import RelayStatus, RelayWorker, acquisition_clock
from .simulator import serve


@dataclass(frozen=True)
class SessionStatus:
    phase: str = "waiting"
    message: str = ""
    windows: int = 0
    capture_path: str = ""
    notice: str = ""


class Session:
    def __init__(self, config: AcquisitionConfig, *, capture_file: str, lsl_name: str,
                 forward: bool, source_id: str = ""):
        self.config = config
        self.history = SpikeHistory()
        self._lock = Lock()
        self._stopping = Event()
        self._status = SessionStatus(message=config.pipe_name)
        self._relay: RelayWorker | None = None
        self._sim_thread = None
        self._capture_file = capture_file
        if forward:
            self.set_relay(True, lsl_name, source_id)
        if config.simulated:
            self._sim_thread = Thread(target=self._simulate, name="pipe-simulator", daemon=True)
            self._sim_thread.start()
        self._worker = Thread(target=self._acquire, name="pipe-acquisition", daemon=True)
        self._worker.start()

    @property
    def status(self) -> SessionStatus:
        with self._lock:
            return self._status

    @property
    def relay_status(self) -> RelayStatus:
        with self._lock:
            return self._relay.status if self._relay is not None else RelayStatus(state="stopped")

    @property
    def relay_alive(self) -> bool:
        with self._lock:
            return self._relay is not None and self._relay.alive

    @property
    def alive(self) -> bool:
        return self._worker.is_alive() or self.relay_alive or bool(self._sim_thread and self._sim_thread.is_alive())

    def set_relay(self, enabled: bool, lsl_name: str, source_id: str = "") -> None:
        with self._lock:
            if enabled:
                if self._stopping.is_set() or (self._relay is not None and self._relay.alive):
                    raise RuntimeError("Wait for the previous LSL relay to finish")
                self._relay = RelayWorker(lsl_name, fixed_source_id=source_id, simulated=self.config.simulated)
            elif self._relay is not None:
                self._relay.finish(drain=False)

    def stop(self) -> None:
        self._stopping.set()
        self.set_relay(False, "")

    def _update(self, **changes) -> None:
        with self._lock:
            self._status = replace(self._status, **changes)

    def _fail(self, message: str) -> None:
        with self._lock:
            if self._status.phase != "error":
                self._status = replace(self._status, phase="error", message=message)
        self.stop()

    def _simulate(self) -> None:
        try:
            serve(self.config.pipe_name, self._stopping)
        except Exception as exc:
            self._fail(f"模拟管道错误：{exc}")

    def _acquire(self) -> None:
        capture = Capture(self._capture_file, self.config, lambda error: self._update(notice=error))
        if capture.path:
            self._update(capture_path=str(capture.path))

        def accept(batch: SpikeBatch) -> None:
            self.history.append(batch)
            with self._lock:
                self._status = replace(self._status, windows=batch.first_window + len(batch.spikes.counts))
                if self._relay is not None:
                    self._relay.offer(batch)
            capture.batch(batch)

        def status(event: AcquisitionStatus) -> None:
            with self._lock:
                if self._status.phase != "error":
                    if event.state == "warning":
                        self._status = replace(self._status, notice=event.message)
                    else:
                        self._status = replace(self._status, phase=event.state, message=event.message)
                if self._relay is not None and event.state == "reconnecting":
                    self._relay.offer(None)
            capture.status(event)

        try:
            run_acquisition(self.config, self._stopping, accept, clock=acquisition_clock(),
                            on_status=status, on_frame=capture.frame)
        except Exception as exc:
            self._fail(str(exc))
        finally:
            capture.close()
            self.stop()
            with self._lock:
                if self._status.phase != "error":
                    self._status = replace(self._status, phase="stopped", message="")
