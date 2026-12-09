import QtQuick
import QtQuick.Controls

Item {
    id: plot
    objectName: "heatmap"
    required property QtObject backend
    readonly property var frame: backend.frame
    readonly property color labels: "#a3b5b7"

    Rectangle {
        id: graph
        objectName: "heatmapCanvas"
        anchors.fill: parent
        anchors.leftMargin: 42
        anchors.rightMargin: 12
        anchors.topMargin: 18
        anchors.bottomMargin: 39
        color: plot.backend.heatmapBackground

        Label {
            anchors.right: parent.left
            anchors.rightMargin: 7
            anchors.bottom: parent.top
            anchors.bottomMargin: 4
            font.pixelSize: 11
            text: "通道"
            color: plot.labels
        }

        Image {
            id: samples
            objectName: "spikeImage"
            anchors.right: parent.right
            anchors.top: parent.top
            width: parent.width * plot.frame.fill
            height: parent.height
            source: plot.frame.channel_count > 0 ? "image://spikes/" + plot.frame.version : ""
            fillMode: Image.Stretch
            cache: false
            smooth: false

            MouseArea {
                id: cursor
                anchors.fill: parent
                acceptedButtons: Qt.NoButton
                hoverEnabled: true
                ToolTip {
                    parent: cursor
                    visible: cursor.containsMouse && text.length > 0
                    delay: 100
                    text: cursor.containsMouse && plot.frame.version && cursor.width > 0 && cursor.height > 0
                        ? plot.backend.sampleAt(cursor.mouseX / cursor.width, cursor.mouseY / cursor.height) : ""
                }
            }
        }

        Repeater {
            model: 6
            delegate: Item {
                required property int index
                x: graph.width * index / 5
                height: graph.height
                Rectangle { width: 1; height: parent.height; color: "#33607f92" }
                Label {
                    anchors.top: parent.bottom
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.topMargin: 5
                    text: Number((plot.frame.seconds * (parent.index / 5 - 1)).toPrecision(2))
                    color: plot.labels
                }
            }
        }

        Repeater {
            model: plot.frame.ticks
            delegate: Label {
                required property var modelData
                x: -width - 7
                y: graph.height * modelData.position - height / 2
                text: modelData.channel
                color: plot.labels
            }
        }

        Rectangle {
            anchors.fill: parent
            color: "transparent"
            border.color: "#3b505e"
        }
        Label {
            anchors.centerIn: parent
            text: "连接上游管道，或启动模拟"
            color: "#49616e"
            visible: plot.frame.channel_count === 0
        }
        Label {
            anchors.top: parent.bottom
            anchors.topMargin: 22
            anchors.horizontalCenter: parent.horizontalCenter
            text: "相对时间 (s)"
            color: plot.labels
        }
    }
}
