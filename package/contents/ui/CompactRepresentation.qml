// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami

MouseArea {
    id: compact

    readonly property bool horizontal: Plasmoid.formFactor === PlasmaCore.Types.Horizontal
    readonly property bool inPanel: Plasmoid.formFactor === PlasmaCore.Types.Horizontal || Plasmoid.formFactor === PlasmaCore.Types.Vertical
    // The system tray forces square icons, so the context label only fits when placed directly on a panel.
    readonly property bool inTray: (Plasmoid.containmentDisplayHints & PlasmaCore.Types.ContainmentForcesSquarePlasmoids) !== 0
    readonly property bool showLabel: horizontal && !inTray && Plasmoid.configuration.showContextInPanel && root.currentContext !== ""

    Layout.minimumWidth: horizontal && !inTray ? row.implicitWidth : Kirigami.Units.iconSizes.small
    Layout.preferredWidth: Layout.minimumWidth
    Layout.minimumHeight: horizontal ? Kirigami.Units.iconSizes.small : width

    hoverEnabled: true
    acceptedButtons: Qt.LeftButton | Qt.MiddleButton
    onClicked: mouse => {
        if (mouse.button === Qt.MiddleButton) {
            root.refresh();
        } else {
            root.expanded = !root.expanded;
        }
    }

    RowLayout {
        id: row
        anchors.fill: parent
        spacing: Kirigami.Units.smallSpacing

        Item {
            Layout.fillHeight: true
            Layout.preferredWidth: compact.horizontal ? height : compact.width
            Layout.maximumWidth: compact.inPanel ? Number.POSITIVE_INFINITY : compact.width

            Kirigami.Icon {
                id: icon
                anchors.fill: parent
                source: Plasmoid.icon
                active: compact.containsMouse
            }

            // Health badge: worst state of all monitored clusters.
            Rectangle {
                width: Math.max(6, Math.round(icon.width * 0.38))
                height: width
                radius: width / 2
                anchors.right: icon.right
                anchors.bottom: icon.bottom
                color: root.severityColor(root.severity)
                border.color: Kirigami.Theme.backgroundColor
                border.width: Math.max(1, Math.round(width / 6))
                visible: root.status !== null || root.lastError !== ""
            }
        }

        // Current context; production contexts get a red background as a safety reminder.
        Rectangle {
            visible: compact.showLabel
            Layout.alignment: Qt.AlignVCenter
            implicitWidth: label.implicitWidth + (root.currentIsProduction ? 2 * Kirigami.Units.smallSpacing : 0)
            implicitHeight: label.implicitHeight
            radius: Kirigami.Units.cornerRadius
            color: root.currentIsProduction ? Kirigami.Theme.negativeBackgroundColor : "transparent"

            // Optional per-context color, drawn as an underline.
            Rectangle {
                visible: root.contextColor(root.currentContext) !== ""
                color: root.contextColor(root.currentContext)
                height: Math.max(2, Math.round(Kirigami.Units.smallSpacing / 2))
                anchors {
                    left: parent.left
                    right: parent.right
                    bottom: parent.bottom
                }
            }

            PlasmaComponents3.Label {
                id: label
                anchors.centerIn: parent
                text: root.currentCluster && root.currentCluster.namespace !== "default"
                    ? root.currentContext + "/" + root.currentCluster.namespace
                    : root.currentContext
                font.bold: root.currentIsProduction
                color: root.currentIsProduction ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
                elide: Text.ElideRight
            }
        }
    }
}
