// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami

// A failing node or pod with a few quick actions ({icon, tip, run}).
RowLayout {
    id: row

    property string severity
    property string title
    property string detail
    property var actions: []

    spacing: Kirigami.Units.smallSpacing

    Rectangle {
        Layout.alignment: Qt.AlignVCenter
        implicitWidth: Kirigami.Units.smallSpacing * 1.5
        implicitHeight: implicitWidth
        radius: width / 2
        color: root.severityColor(row.severity)
    }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 0

        PlasmaComponents3.Label {
            Layout.fillWidth: true
            text: row.title
            elide: Text.ElideMiddle
            textFormat: Text.PlainText
        }
        PlasmaComponents3.Label {
            Layout.fillWidth: true
            text: row.detail
            font: Kirigami.Theme.smallFont
            color: root.severityColor(row.severity)
            elide: Text.ElideRight
            textFormat: Text.PlainText
        }
    }

    Repeater {
        model: row.actions
        delegate: PlasmaComponents3.ToolButton {
            icon.name: modelData.icon
            onClicked: modelData.run()
            PlasmaComponents3.ToolTip.text: modelData.tip
            PlasmaComponents3.ToolTip.visible: hovered
            Accessible.name: modelData.tip
        }
    }
}
