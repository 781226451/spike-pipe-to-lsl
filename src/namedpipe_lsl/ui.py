"""Qt Quick entry point and the bridge from QML to an acquisition session."""

import os
import sys
from configparser import ConfigParser, Error as ConfigError
from pathlib import Path

import numpy as np
from PySide6.QtCore import QIODevice, QObject, Property, QSaveFile, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtQuickControls2 import QQuickStyle

from .acquisition import AcquisitionConfig
from .history import History
from .protocols import STRATEGIES
from .session import Session
from .simulator import simulation_name
from .transport import default_pipe_name

HEATMAP_STOPS = ("#f3f6f8", "#cbdfe4", "#83adb9", "#4a778c", "#21445c")


def _read_lsl_config(path: Path) -> tuple[str, ConfigParser]:
    try:
        contents = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        contents = ""
    config = ConfigParser(interpolation=None, delimiters=("=",), comment_prefixes=(";",))
    config.optionxform = str
    config.read_string(contents, source=str(path))
    return contents, config


def _with_discovery_scope(contents: str, scope: str) -> str:
    lines = contents.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in contents else "\n"
    entry = f"ResolveScope = {scope}{newline}"
    for section, line in enumerate(lines):
        if line.strip() == "[multicast]":
            for index in range(section + 1, len(lines)):
                option = lines[index].strip()
                if option.startswith("["):
                    break
                if option.partition("=")[0].strip() == "ResolveScope":
                    lines[index] = entry
                    return "".join(lines)
            if not line.endswith(("\r", "\n")):
                lines[section] += newline
            lines.insert(section + 1, entry)
            return "".join(lines)
    separator = newline if contents and not contents.endswith(("\r", "\n")) else ""
    return f"{contents}{separator}[multicast]{newline}{entry}"


class SpikeImageProvider(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)
        stops = [QColor(color).getRgb()[:3] for color in HEATMAP_STOPS]
        positions = np.linspace(0, 255, len(stops))
        indices = np.arange(256, dtype=np.uint8)
        channels = [np.interp(indices, positions, values).round().astype(int) for values in zip(*stops)]
        self._colors = [QColor(*values).rgba() for values in zip(*channels)]
        self.image = QImage()
        self.legend = self._indexed_image(indices.reshape(1, -1))

    def _indexed_image(self, levels: np.ndarray) -> QImage:
        pixels = np.ascontiguousarray(levels)
        height, width = pixels.shape
        image = QImage(pixels.data, width, height, pixels.strides[0], QImage.Format.Format_Indexed8).copy()
        image.setColorTable(self._colors)
        return image

    def update_counts(self, counts: np.ndarray, scale: float) -> None:
        levels = np.minimum(counts.T * (255 / scale), 255).astype(np.uint8)
        self.image = self._indexed_image(levels)

    def requestImage(self, image_id, size, requested_size):
        image = self.legend if image_id == "legend" else self.image
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        if requested_size.isValid():
            return image.scaled(requested_size)
        return image


class ViewerController(QObject):
    stateChanged = Signal()
    frameChanged = Signal()
    closeReady = Signal()

    def __init__(self, provider: SpikeImageProvider, parent: QObject):
        super().__init__(parent)
        self.provider = provider
        self.session: Session | None = None
        self.history: History | None = None
        self.frame_version = 0
        self.relay_command_error = ""
        self.pipe_name = default_pipe_name()
        self._lsl_config_path = Path.cwd() / "lsl_api.cfg"
        self._state = dict(busy=False, stopping=False, closing=False, forward=False,
                           can_edit_stream=True, can_toggle_forward=True, status="待连接", phase="idle",
                           detail="", relay_detail="关闭", received="0", sent="0",
                           discovery_scope="", discovery_detail="")
        self._frame = dict(version=0, channel_count=0, ticks=[], fill=0, seconds=5, bin_ms=0, scale=20)
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self.refresh)
        try:
            _, scope = self._discovery_config()
            self._update_state(discovery_scope=scope)
        except (OSError, ValueError, ConfigError) as exc:
            self._update_state(discovery_detail=str(exc))

    @Property("QVariantMap", notify=stateChanged)
    def state(self):
        return self._state

    @Property("QVariantMap", notify=frameChanged)
    def frame(self):
        return self._frame

    @Property(QColor, constant=True)
    def heatmapBackground(self):
        return self.provider.legend.pixelColor(0, 0)

    @Property(str, constant=True)
    def defaultPipeName(self):
        return self.pipe_name

    @Property("QVariantList", constant=True)
    def protocolOptions(self):
        return [{"label": "自动", "value": "auto"}] + [
            {"label": strategy.label, "value": strategy.name} for strategy in STRATEGIES.values()
        ]

    def _update_state(self, **changes) -> None:
        updated = self._state | changes
        if updated != self._state:
            self._state = updated
            self.stateChanged.emit()

    def _discovery_config(self) -> tuple[str, str]:
        override = os.environ.get("LSLAPICFG")
        if override:
            path = Path(override)
            if path.is_file() and path.resolve() != self._lsl_config_path.resolve():
                raise ValueError("发现范围由 LSLAPICFG 指向的配置文件管理。")
        if not self._lsl_config_path.is_file():
            home_config = Path(os.environ.get("HOME") or Path.home()) / "lsl_api" / "lsl_api.cfg"
            if home_config.is_file() or Path("/etc/lsl_api/lsl_api.cfg").is_file():
                raise ValueError("发现范围由外部 lsl_api.cfg 管理。")
        contents, config = _read_lsl_config(self._lsl_config_path)
        addresses = config.get("multicast", "AddressesOverride", fallback="{}")
        if addresses.strip("{} \t") or config.getint("multicast", "TTLOverride", fallback=-1) >= 0:
            raise ValueError("当前配置自定义了发现地址或 TTL，请在 lsl_api.cfg 中调整。")
        return contents, config.get("multicast", "ResolveScope", fallback="site") or "site"

    @Slot(str)
    def setDiscoveryScope(self, scope: str) -> None:
        if scope not in ("link", "site") or self._state["closing"]:
            return
        try:
            contents, current = self._discovery_config()
            if scope == current:
                return
            data = _with_discovery_scope(contents, scope).encode("utf-8")
            output = QSaveFile(str(self._lsl_config_path))
            if (not output.open(QIODevice.OpenModeFlag.WriteOnly)
                    or output.write(data) != len(data) or not output.commit()):
                raise OSError(output.errorString())
        except (OSError, ValueError, ConfigError) as exc:
            self._update_state(discovery_detail=f"无法保存发现范围。{exc}")
            return
        self._update_state(discovery_scope=scope, discovery_detail="重启查看器后生效。")

    @Slot(bool, str, str, float, bool, str, str)
    def start(self, simulated: bool, pipe_name: str, protocol: str, bin_ms: float,
              capture: bool, stream_name: str, source_id: str) -> None:
        if self.session is not None or self._state["closing"]:
            return
        try:
            config = AcquisitionConfig(
                simulation_name() if simulated else pipe_name.strip(),
                "motorbci" if simulated else protocol, bin_ms, simulated=simulated,
            )
            self.session = Session(config, capture_file="auto" if capture else "",
                                   lsl_name=stream_name, forward=self._state["forward"], source_id=source_id)
        except (OSError, ValueError, RuntimeError) as exc:
            self._update_state(status="启动失败", phase="error", detail=str(exc))
            return
        self.relay_command_error = ""
        self.history = None
        self.provider.image = QImage()
        self._frame = dict(version=self.frame_version, channel_count=0, ticks=[], fill=0, seconds=5, bin_ms=0, scale=20)
        self.frameChanged.emit()
        self.timer.start()
        self.refresh()

    @Slot()
    def stop(self) -> None:
        if self.session is not None:
            self._update_state(stopping=True)
            self.session.stop()
            self.refresh()

    @Slot(result=bool)
    def requestClose(self) -> bool:
        if self.session is None:
            return True
        self._update_state(closing=True)
        self.stop()
        return False

    @Slot(bool, str, str)
    def setForwarding(self, enabled: bool, stream_name: str, source_id: str) -> None:
        self.relay_command_error = ""
        if self.session is None:
            self._update_state(forward=enabled, relay_detail="连接后启用" if enabled else "关闭")
            return
        try:
            self.session.set_relay(enabled, stream_name, source_id)
        except (ValueError, RuntimeError) as exc:
            enabled = False
            self.relay_command_error = str(exc)
        self._update_state(forward=enabled)
        self.refresh()

    def _display(self, history: History) -> None:
        self.history = history
        values = history.counts.ravel()
        scale = max(20.0, float(np.percentile(values[::max(1, len(values) // 4096)], 99)))
        self.provider.update_counts(history.counts, scale)
        columns, channels = history.counts.shape
        self.frame_version += 1
        bins_ms = history.format.window_ms
        ticks = sorted({channels * tick // 6 for tick in range(6)} | {channels - 1})
        self._frame = dict(
            version=self.frame_version, channel_count=channels, fill=columns / history.capacity,
            scale=scale, bin_ms=bins_ms, seconds=history.capacity * bins_ms / 1000,
            ticks=[{"position": (index + 0.5) / channels, "channel": history.format.channel_ids[index]}
                   for index in ticks],
        )
        self.frameChanged.emit()

    @Slot(float, float, result=str)
    def sampleAt(self, x: float, y: float) -> str:
        history = self.history
        if history is None or not (0 <= x <= 1 and 0 <= y <= 1):
            return ""
        rows, channels = history.counts.shape
        row = min(rows - 1, int(rows * x))
        channel = min(channels - 1, int(channels * y))
        seconds = (row - rows + 1) * history.format.window_ms / 1000
        return f"通道 {history.format.channel_ids[channel]} · {seconds:.3f} s · {history.counts[row, channel]} spikes"

    def refresh(self) -> None:
        session = self.session
        if session is None:
            return
        status = session.status
        relay = session.relay_status
        revision = self.history.revision if self.history is not None else -1
        history = session.history.snapshot(revision)
        if history is not None:
            self._display(history)

        busy = session.alive
        stopping = self._state["stopping"] and busy
        closing = self._state["closing"]
        forward = self._state["forward"] and relay.state != "error"
        if relay.state == "error":
            relay_detail = relay.error
        elif self.relay_command_error:
            relay_detail = self.relay_command_error
        elif relay.state == "publishing" and forward:
            relay_detail = f"{relay.name}\n{relay.name}_metadata\nSource ID  {relay.source_id}"
        elif session.relay_alive:
            relay_detail = "等待数据" if forward else "正在停止转发"
        else:
            relay_detail = "连接后启用" if forward else "关闭"

        phase = "stopping" if stopping else status.phase
        status_text = {"waiting": "等待上游", "connected": "已连接", "reconnecting": "正在重连",
                       "stopped": "已断开", "error": "采集失败", "stopping": "正在停止"}[phase]
        if session.config.simulated:
            status_text += " · 模拟"
        detail = "  ·  ".join(filter(None, (status.message, status.notice, status.capture_path)))
        self._update_state(busy=busy, stopping=stopping, forward=forward, status=status_text, phase=phase,
                           detail=detail, relay_detail=relay_detail,
                           can_edit_stream=not (closing or stopping or session.relay_alive),
                           can_toggle_forward=not (closing or stopping) and (forward or not session.relay_alive),
                           received=f"{status.windows:,}", sent=f"{relay.windows:,}")
        if not busy:
            self.session = None
            self.timer.stop()
            if closing:
                QTimer.singleShot(0, self.closeReady.emit)


def load_viewer(*, simulate: bool = False) -> tuple[QQmlApplicationEngine, ViewerController]:
    QQuickStyle.setStyle("Basic")
    engine = QQmlApplicationEngine()
    provider = SpikeImageProvider()
    engine.addImageProvider("spikes", provider)
    controller = ViewerController(provider, engine)
    engine.setInitialProperties({"backend": controller, "startSimulation": simulate})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).with_name("qml") / "Main.qml")))
    if not engine.rootObjects():
        raise RuntimeError("Could not load the Qt Quick viewer")
    return engine, controller


def main(*, simulate: bool = False) -> int:
    app = QGuiApplication([sys.argv[0]])
    app.setFont(QFont("Segoe UI", 10))
    engine, controller = load_viewer(simulate=simulate)
    return app.exec()
