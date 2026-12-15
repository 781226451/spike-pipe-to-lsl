import time

import numpy as np
import pytest

from namedpipe_lsl.acquisition import ReceiveClock, SpikeBatch
from namedpipe_lsl.history import SpikeHistory
from namedpipe_lsl.protocols import DecodedSpikes, SpikeFormat


def test_history_wrap_and_reset_on_new_connection():
    history = SpikeHistory(seconds=0.06)
    format = SpikeFormat("motorbci", (1, 2), 20, 2)
    clock = ReceiveClock(10, 1, 2)
    for index in (0, 2):
        values = np.array([[index, 255], [index + 1, 128]], dtype=np.uint32)
        history.append(SpikeBatch(DecodedSpikes(format, values, 0, {}), clock, index, 1))
    snapshot = history.snapshot(-1)
    assert snapshot.counts.tolist() == [[1, 128], [2, 255], [3, 128]]
    assert history.snapshot(snapshot.revision) is None
    data = DecodedSpikes(format, np.array([[14, 255]], dtype=np.uint32), 0, {})
    history.append(SpikeBatch(data, clock, 4, 2))
    assert history.snapshot(snapshot.revision).counts.tolist() == [[14, 255]]


def test_heatmap_and_legend_share_a_light_to_dark_scale():
    from namedpipe_lsl.ui import SpikeImageProvider

    provider = SpikeImageProvider()
    provider.update_counts(np.array([[0, 30], [10, 20], [25, 0]], dtype=np.uint32), scale=20)
    image, legend = provider.image, provider.legend
    low = legend.pixelColor(0, 0)
    middle = legend.pixelColor(127, 0)
    high = legend.pixelColor(255, 0)
    assert high.lightness() < middle.lightness() < low.lightness()
    assert low.lightness() > 230
    assert image.pixelColor(0, 0) == image.pixelColor(2, 1) == low
    assert image.pixelColor(1, 0) == middle
    assert image.pixelColor(2, 0) == image.pixelColor(1, 1) == high


def test_discovery_checkbox_saves_scope_and_preserves_other_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("QT_QUICK_BACKEND", "software")
    monkeypatch.delenv("LSLAPICFG", raising=False)
    monkeypatch.chdir(tmp_path)
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest

    from namedpipe_lsl.ui import load_viewer

    config = tmp_path / "lsl_api.cfg"
    original = b"; lab config\r\n[multicast]\r\nResolveScope = link\r\n[lab]\r\nSessionID = test-lab\r\n"
    config.write_bytes(original)
    app = QGuiApplication.instance() or QGuiApplication([])
    engine, controller = load_viewer()
    window = engine.rootObjects()[0]

    checkbox = window.findChild(QQuickItem, "localDiscoveryCheck")

    def click():
        point = checkbox.mapToScene(QPointF(checkbox.width() / 2, checkbox.height() / 2))
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point.toPoint())
        app.processEvents()

    try:
        app.processEvents()
        assert checkbox.property("checked")
        click()
        assert not checkbox.property("checked")
        assert controller.state["discovery_scope"] == "site"
        assert "重启" in controller.state["discovery_detail"]
        assert config.read_bytes() == original.replace(b"ResolveScope = link", b"ResolveScope = site")

        click()
        assert checkbox.property("checked")
        assert controller.state["discovery_scope"] == "link"
        assert config.read_bytes() == original

        config.unlink()
        config.mkdir()
        click()
        assert checkbox.property("checked")
        assert "无法保存" in controller.state["discovery_detail"]
    finally:
        window.close()


@pytest.mark.parametrize("forward_before_connect", (False, True))
def test_gui_keeps_preview_after_relay_error_and_closes(monkeypatch, forward_before_connect):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("QT_QUICK_BACKEND", "software")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickItem, QQuickWindow
    from PySide6.QtTest import QTest

    from namedpipe_lsl import lsl_output
    from namedpipe_lsl.ui import load_viewer

    attempted = []

    def fail_resolve(name, simulated, *, fixed_source_id):
        attempted.append((name, fixed_source_id))
        raise OSError("simulated LSL discovery failure")

    monkeypatch.setattr(lsl_output, "choose_name", fail_resolve)

    app = QGuiApplication.instance() or QGuiApplication([])
    engine, controller = load_viewer()
    window = engine.rootObjects()[0]
    assert isinstance(window, QQuickWindow)
    if not forward_before_connect:
        window.resize(window.minimumWidth(), window.minimumHeight())

    def click(name):
        item = window.findChild(QQuickItem, name)
        position = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, position.toPoint())

    def wait_until(predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        return predicate()

    try:
        assert wait_until(window.isExposed)
        assert window.findChild(QQuickItem, "protocolPicker").property("currentValue") == "auto"
        legend = window.findChild(QQuickItem, "spikeLegend")
        assert legend.property("sourceSize").width() == 256
        canvas = window.findChild(QQuickItem, "heatmapCanvas")
        background = canvas.property("color")
        assert background == controller.provider.legend.pixelColor(0, 0)
        settings = window.findChild(QQuickItem, "settingsScroll")
        heatmap = window.findChild(QQuickItem, "heatmap")
        assert heatmap.mapToScene(QPointF()).x() >= settings.mapToScene(QPointF(settings.width(), 0)).x()
        window.findChild(QQuickItem, "streamName").setProperty("text", "spike_counts_test")
        window.findChild(QQuickItem, "sourceId").setProperty("text", "spike-test-1")
        if forward_before_connect:
            click("forwardCheck")
        click("simulateButton")
        assert wait_until(lambda: controller.frame["channel_count"] == 64), controller.state["detail"]
        image = window.findChild(QQuickItem, "spikeImage")
        assert image.property("sourceSize").height() == 64
        assert canvas.property("color") == background
        assert controller.provider.image.color(0) == background.rgba()
        assert controller.state["sent"] == "0"
        assert "spikes" in controller.sampleAt(0.5, 0.5)

        if not forward_before_connect:
            click("forwardCheck")
        assert wait_until(lambda: "simulated LSL discovery failure" in controller.state["relay_detail"])
        assert attempted == [("spike_counts_test", "spike-test-1")]
        assert not window.findChild(QQuickItem, "forwardCheck").property("checked")
        revision = controller.frame["version"]
        assert wait_until(lambda: controller.frame["version"] > revision)
        if not forward_before_connect:
            click("disconnectButton")
            assert wait_until(lambda: controller.session is None)
    finally:
        window.close()
        assert wait_until(lambda: not window.isVisible() and controller.session is None), controller.state["detail"]
