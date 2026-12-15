import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    required property QtObject backend
    property bool startSimulation: false
    readonly property var viewState: backend.state
    readonly property var frame: backend.frame
    readonly property color ink: "#ecf4f4"
    readonly property color muted: "#a1b3bb"
    readonly property color outline: "#34454e"
    readonly property color accent: "#81dbc3"
    readonly property color panelColor: "#172128"
    readonly property color inputColor: "#111b22"

    visible: true
    width: 1160
    height: 700
    minimumWidth: 820
    minimumHeight: 570
    title: "Spike 计数监视器"
    color: "#10171d"
    palette.windowText: ink
    palette.text: ink
    palette.buttonText: ink
    palette.base: inputColor
    palette.button: "#22313a"
    palette.mid: outline
    palette.highlight: accent
    palette.highlightedText: "#102724"
    palette.disabled.text: "#7a8c95"
    palette.disabled.windowText: "#7a8c95"
    palette.disabled.buttonText: "#7a8c95"

    function connectPipe(simulated) {
        backend.start(simulated, pipeName.text, protocolPicker.currentValue,
                      statsWindow.value / 100, capture.checked, streamName.text, sourceId.text)
    }

    Component.onCompleted: {
        if (startSimulation)
            connectPipe(true)
    }
    onClosing: function(closeEvent) { closeEvent.accepted = backend.requestClose() }

    Connections {
        target: window.backend
        function onCloseReady() { window.close() }
    }

    component SectionTitle: Label {
        color: window.ink
        font.pixelSize: 16
        font.weight: Font.DemiBold
    }

    component FieldLabel: Label {
        color: window.muted
        font.pixelSize: 12
    }

    component Panel: Rectangle {
        color: window.panelColor
        radius: 10
        border.color: "#2b3b44"
    }

    component FieldBackground: Rectangle {
        implicitHeight: 34
        radius: 6
        color: window.inputColor
        border.color: parent.activeFocus ? window.accent : window.outline
    }

    component EntryField: TextField {
        Layout.fillWidth: true
        selectByMouse: true
        placeholderTextColor: "#81949c"
        leftPadding: 9
        rightPadding: 9
        topPadding: 7
        bottomPadding: 7
        background: FieldBackground {}
    }

    component ActionButton: Button {
        id: button
        property bool primary: false
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        implicitHeight: 34
        contentItem: Text {
            text: button.text
            font: button.font
            color: !button.enabled ? "#7a8c95" : button.primary ? "#102724" : window.ink
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 6
            color: button.primary && button.enabled ? (button.hovered ? "#a3efd9" : window.accent)
                                                    : button.hovered && button.enabled ? "#2c3f48" : "#21313a"
            border.color: button.primary && button.enabled || button.activeFocus ? window.accent : window.outline
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: window.width >= 1000 ? 20 : 14
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            Label {
                text: window.title
                color: window.ink
                font.pixelSize: 24
                font.bold: true
                Layout.fillWidth: true
            }
            Rectangle {
                id: statusPill
                readonly property string phase: window.viewState.phase
                readonly property color statusColor: phase === "connected" ? window.accent
                    : phase === "error" ? "#ffaaa4"
                    : phase === "waiting" || phase === "reconnecting" || phase === "stopping" ? "#f4ce8a"
                    : window.muted
                implicitWidth: statusContent.implicitWidth + 22
                implicitHeight: statusContent.implicitHeight + 12
                radius: height / 2
                color: "#19252d"
                border.color: window.outline
                RowLayout {
                    id: statusContent
                    anchors.centerIn: parent
                    spacing: 6
                    Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: statusPill.statusColor }
                    Label {
                        objectName: "statusBadge"
                        text: window.viewState.status
                        color: statusPill.statusColor
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 12

            ScrollView {
                id: settings
                objectName: "settingsScroll"
                Layout.preferredWidth: Math.max(272, Math.min(320, window.width * 0.27))
                Layout.fillHeight: true
                contentWidth: availableWidth
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                ColumnLayout {
                    width: settings.availableWidth
                    spacing: 10

                    Panel {
                        Layout.fillWidth: true
                        implicitHeight: acquisitionFields.implicitHeight + 26
                        ColumnLayout {
                            id: acquisitionFields
                            anchors.fill: parent
                            anchors.margins: 13
                            spacing: 7
                            SectionTitle { text: "管道采集"; Layout.bottomMargin: 1 }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                FieldLabel { text: "管道名" }
                                EntryField {
                                    id: pipeName
                                    objectName: "pipeName"
                                    Accessible.name: "管道名"
                                    text: window.backend.defaultPipeName
                                    enabled: !window.viewState.busy && !window.viewState.closing
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 140
                                    spacing: 4
                                    FieldLabel { text: "协议" }
                                    ComboBox {
                                        id: protocolPicker
                                        objectName: "protocolPicker"
                                        Accessible.name: "协议"
                                        Layout.fillWidth: true
                                        model: window.backend.protocolOptions
                                        textRole: "label"
                                        valueRole: "value"
                                        enabled: pipeName.enabled
                                        background: FieldBackground {}
                                        indicator: Item {
                                            width: 10
                                            height: 8
                                            x: protocolPicker.width - width - 10
                                            y: (protocolPicker.height - height) / 2
                                            Rectangle {
                                                x: 0; y: 2; width: 6; height: 1
                                                rotation: 45; transformOrigin: Item.Left
                                                color: window.muted
                                            }
                                            Rectangle {
                                                x: 4; y: 6; width: 6; height: 1
                                                rotation: -45; transformOrigin: Item.Left
                                                color: window.muted
                                            }
                                        }
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 108
                                    spacing: 4
                                    FieldLabel { text: "CLI 窗口 (ms)" }
                                    SpinBox {
                                        id: statsWindow
                                        objectName: "statsWindow"
                                        Accessible.name: "CLI 统计窗口 (ms)"
                                        Layout.fillWidth: true
                                        leftPadding: 22
                                        rightPadding: 22
                                        from: 1
                                        to: 6000000
                                        value: 2000
                                        stepSize: 100
                                        editable: true
                                        enabled: pipeName.enabled
                                        validator: DoubleValidator {
                                            bottom: statsWindow.from / 100
                                            top: statsWindow.to / 100
                                            decimals: 2
                                            notation: DoubleValidator.StandardNotation
                                            locale: statsWindow.locale.name
                                        }
                                        textFromValue: function(value, locale) {
                                            return Number(value / 100).toLocaleString(locale, "f", 2)
                                        }
                                        valueFromText: function(text, locale) {
                                            return Math.round(Number.fromLocaleString(locale, text) * 100)
                                        }
                                        background: FieldBackground {}
                                        up.indicator: Label {
                                            x: statsWindow.width - width - 1
                                            y: 1
                                            width: 21
                                            height: statsWindow.height - 2
                                            text: "+"
                                            color: statsWindow.enabled ? window.ink : window.muted
                                            horizontalAlignment: Text.AlignHCenter
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                        down.indicator: Label {
                                            x: 1
                                            y: 1
                                            width: 21
                                            height: statsWindow.height - 2
                                            text: "−"
                                            color: statsWindow.enabled ? window.ink : window.muted
                                            horizontalAlignment: Text.AlignHCenter
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                    }
                                }
                            }
                            CheckBox {
                                id: capture
                                text: "保存 JSONL 诊断记录"
                                enabled: pipeName.enabled
                                topPadding: 2
                                bottomPadding: 2
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                ActionButton {
                                    objectName: window.viewState.busy ? "disconnectButton" : "connectButton"
                                    text: window.viewState.busy ? "断开" : "连接"
                                    primary: !window.viewState.busy
                                    enabled: !window.viewState.stopping && !window.viewState.closing
                                    onClicked: {
                                        if (window.viewState.busy)
                                            window.backend.stop()
                                        else
                                            window.connectPipe(false)
                                    }
                                }
                                ActionButton {
                                    objectName: "simulateButton"
                                    text: "模拟管道"
                                    enabled: pipeName.enabled
                                    onClicked: window.connectPipe(true)
                                }
                            }
                        }
                    }

                    Panel {
                        Layout.fillWidth: true
                        implicitHeight: lslFields.implicitHeight + 26
                        ColumnLayout {
                            id: lslFields
                            anchors.fill: parent
                            anchors.margins: 13
                            spacing: 7
                            RowLayout {
                                Layout.fillWidth: true
                                SectionTitle { text: "LSL 转发"; Layout.fillWidth: true }
                                Switch {
                                    id: relaySwitch
                                    objectName: "forwardCheck"
                                    Accessible.name: "启用 LSL 转发"
                                    enabled: window.viewState.can_toggle_forward
                                    checked: window.viewState.forward
                                    onToggled: window.backend.setForwarding(checked, streamName.text, sourceId.text)
                                    indicator: Rectangle {
                                        implicitWidth: 42
                                        implicitHeight: 22
                                        y: (relaySwitch.height - height) / 2
                                        radius: height / 2
                                        color: relaySwitch.checked ? "#29544a" : "#293740"
                                        border.color: relaySwitch.activeFocus ? window.accent : window.outline
                                        Rectangle {
                                            x: relaySwitch.checked ? parent.width - width - 3 : 3
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 16
                                            height: width
                                            radius: width / 2
                                            color: relaySwitch.checked ? window.accent : window.muted
                                        }
                                    }
                                }
                            }
                            CheckBox {
                                objectName: "localDiscoveryCheck"
                                readonly property string scope: window.viewState.discovery_scope
                                readonly property int savedCheckState: {
                                    if (scope === "link")
                                        return Qt.Checked
                                    return scope === "site" || scope === "" ? Qt.Unchecked : Qt.PartiallyChecked
                                }
                                text: "仅同一子网自动发现"
                                enabled: scope !== "" && !window.viewState.closing
                                topPadding: 2
                                bottomPadding: 2
                                checkState: savedCheckState
                                nextCheckState: function() {
                                    window.backend.setDiscoveryScope(checkState === Qt.Checked ? "site" : "link")
                                    return savedCheckState
                                }
                            }
                            FieldLabel {
                                objectName: "discoveryScopeDetail"
                                Layout.fillWidth: true
                                text: window.viewState.discovery_detail
                                visible: text.length > 0
                                wrapMode: Text.Wrap
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                FieldLabel { text: "LSL Name" }
                                EntryField {
                                    id: streamName
                                    objectName: "streamName"
                                    Accessible.name: "LSL Name"
                                    text: "spike_counts"
                                    placeholderText: "计数流名称"
                                    enabled: window.viewState.can_edit_stream
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                FieldLabel { text: "Source ID" }
                                EntryField {
                                    id: sourceId
                                    objectName: "sourceId"
                                    Accessible.name: "Source ID"
                                    placeholderText: "留空自动生成"
                                    enabled: window.viewState.can_edit_stream
                                }
                            }
                            FieldLabel {
                                objectName: "relayDetail"
                                Layout.fillWidth: true
                                visible: text !== "关闭"
                                text: window.viewState.relay_detail
                                wrapMode: Text.Wrap
                                padding: 8
                                background: Rectangle { color: window.inputColor; radius: 6 }
                            }
                        }
                    }
                }
            }

            Panel {
                Layout.fillWidth: true
                Layout.fillHeight: true
                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10
                    RowLayout {
                        Layout.fillWidth: true
                        SectionTitle { text: "Spike Count"; Layout.fillWidth: true }
                        FieldLabel { text: "0" }
                        Rectangle {
                            Layout.preferredWidth: 84
                            Layout.preferredHeight: 9
                            radius: 2
                            border.color: window.outline
                            Image {
                                objectName: "spikeLegend"
                                anchors.fill: parent
                                anchors.margins: 1
                                source: "image://spikes/legend"
                                fillMode: Image.Stretch
                            }
                        }
                        FieldLabel { text: Number(window.frame.scale.toPrecision(3)) + " spikes" }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: metrics.implicitHeight + 16
                        radius: 7
                        color: window.inputColor
                        border.color: "#293b44"
                        RowLayout {
                            id: metrics
                            anchors.fill: parent
                            anchors.margins: 8
                            Repeater {
                                model: [
                                    { title: "通道数", value: window.frame.channel_count || "—" },
                                    { title: "窗口长度", value: window.frame.bin_ms ? window.frame.bin_ms + " ms" : "—" },
                                    { title: "已接收", value: window.viewState.received },
                                    { title: "已转发", value: window.viewState.sent }
                                ]
                                delegate: Item {
                                    id: metric
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: metricText.implicitHeight
                                    ColumnLayout {
                                        id: metricText
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.leftMargin: 4
                                        anchors.top: parent.top
                                        spacing: 2
                                        FieldLabel { text: metric.modelData.title }
                                        Label {
                                            Layout.fillWidth: true
                                            text: metric.modelData.value
                                            font.pixelSize: 18
                                            font.weight: Font.DemiBold
                                            elide: Text.ElideRight
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Heatmap {
                        backend: window.backend
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                    }
                }
            }
        }

        FieldLabel {
            id: detail
            objectName: "statusDetail"
            Layout.fillWidth: true
            visible: text.length > 0
            text: window.viewState.detail
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
            padding: 8
            background: Panel {}
            ToolTip.visible: statusHover.hovered && truncated
            ToolTip.text: detail.text
            HoverHandler { id: statusHover }
        }
    }
}
