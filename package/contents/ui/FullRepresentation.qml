// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.components as PlasmaComponents3
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami

PlasmaExtras.Representation {
    id: full

    Layout.minimumWidth: Kirigami.Units.gridUnit * 22
    Layout.minimumHeight: Kirigami.Units.gridUnit * 16
    Layout.preferredWidth: Kirigami.Units.gridUnit * 28
    Layout.preferredHeight: Kirigami.Units.gridUnit * 26

    collapseMarginsHint: true

    header: PlasmaExtras.PlasmoidHeading {
        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing

            RowLayout {
                Layout.fillWidth: true

                Kirigami.Heading {
                    Layout.fillWidth: true
                    level: 3
                    text: root.currentContext !== "" ? root.currentContext : i18n("Kubernetes")
                    color: root.currentIsProduction ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
                    elide: Text.ElideRight
                }

                PlasmaComponents3.Label {
                    visible: root.currentIsProduction
                    text: i18n("PRODUCTION")
                    font.bold: true
                    color: Kirigami.Theme.negativeTextColor
                }

                PlasmaComponents3.BusyIndicator {
                    implicitWidth: Kirigami.Units.iconSizes.smallMedium
                    implicitHeight: implicitWidth
                    running: root.busy
                    visible: root.busy
                }

                PlasmaComponents3.ToolButton {
                    icon.name: "view-refresh"
                    enabled: !root.busy
                    onClicked: root.refresh()
                    PlasmaComponents3.ToolTip.text: i18n("Refresh")
                    PlasmaComponents3.ToolTip.visible: hovered
                    Accessible.name: i18n("Refresh")
                }

                PlasmaComponents3.ToolButton {
                    icon.name: "configure"
                    onClicked: Plasmoid.internalAction("configure").trigger()
                    PlasmaComponents3.ToolTip.text: i18n("Configure...")
                    PlasmaComponents3.ToolTip.visible: hovered
                    Accessible.name: i18n("Configure...")
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: root.currentCluster !== null && root.currentCluster.reachable

                PlasmaComponents3.Label {
                    text: i18n("Namespace:")
                }

                NamespacePicker {
                    id: nsPicker
                    Layout.fillWidth: true
                    namespaces: root.currentCluster && root.currentCluster.namespaces ? root.currentCluster.namespaces : []
                    current: root.currentCluster ? root.currentCluster.namespace : ""
                    onPicked: ns => root.setNamespace(root.currentContext, ns)
                    Connections {
                        target: root
                        function onCurrentContextChanged() { nsPicker.clearPending(); }
                        function onActionErrorChanged() {
                            if (root.actionError !== "") {
                                nsPicker.clearPending();
                            }
                        }
                    }
                }

                PlasmaComponents3.ToolButton {
                    icon.name: "view-filter"
                    checkable: true
                    checked: root.cfg.currentNamespaceOnly
                    onToggled: Plasmoid.configuration.currentNamespaceOnly = checked
                    PlasmaComponents3.ToolTip.text: checked
                        ? i18n("Showing only this namespace of the current context; click to show all namespaces")
                        : i18n("Show only this namespace of the current context")
                    PlasmaComponents3.ToolTip.visible: hovered
                    Accessible.name: i18n("Show only this namespace")
                }

                PlasmaComponents3.ToolButton {
                    visible: root.status !== null && root.status.k9s !== ""
                    icon.name: "utilities-terminal"
                    text: i18n("k9s")
                    onClicked: root.openK9s(root.currentContext)
                    PlasmaComponents3.ToolTip.text: i18n("Open k9s for the current context")
                    PlasmaComponents3.ToolTip.visible: hovered
                }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Kirigami.Units.smallSpacing

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            type: Kirigami.MessageType.Error
            text: root.actionError
            visible: root.actionError !== ""
            showCloseButton: true
            onVisibleChanged: if (!visible) root.actionError = ""
        }

        PlasmaComponents3.ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true

            contentItem: ListView {
                id: list
                model: root.clusters
                spacing: Kirigami.Units.smallSpacing
                clip: true
                reuseItems: false
                delegate: ClusterDelegate {
                    width: list.width
                }

                PlasmaExtras.PlaceholderMessage {
                    anchors.centerIn: parent
                    width: parent.width - Kirigami.Units.gridUnit * 2
                    visible: list.count === 0
                    iconName: root.lastError !== "" || (root.status && root.status.error) ? "data-error" : "network-server"
                    text: {
                        if (root.lastError !== "") return i18n("Cannot read cluster status");
                        if (!root.status) return i18n("Checking clusters...");
                        if (root.status.error) return i18n("Cannot read kubeconfig");
                        return i18n("No contexts to monitor");
                    }
                    explanation: root.lastError !== "" ? root.lastError : (root.status && root.status.error ? root.status.error : "")
                }
            }
        }

        PlasmaComponents3.Label {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
            font: Kirigami.Theme.smallFont
            opacity: 0.7
            visible: root.status !== null
            text: i18n("Updated %1", Qt.formatTime(root.lastUpdate, Qt.locale().timeFormat(Locale.ShortFormat)))
        }
    }
}
