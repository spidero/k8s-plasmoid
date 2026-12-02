// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami

// One cluster (kubeconfig context): status line, actions and, when expanded, its problems.
ColumnLayout {
    id: delegate

    required property var modelData
    readonly property var cluster: modelData
    readonly property var nodeProblems: cluster.reachable ? cluster.nodes.problems : []
    readonly property var podProblems: cluster.reachable ? cluster.pods.problems : []
    readonly property var workloadProblems: cluster.reachable && cluster.workloads ? cluster.workloads : []
    readonly property var certProblems: (cluster.certs || []).filter(c => c.severity !== "ok")
    readonly property var events: cluster.reachable && cluster.events ? cluster.events.items : []
    readonly property int hiddenPods: cluster.reachable ? cluster.pods.problemCount - cluster.pods.problems.length : 0
    readonly property int problemCount: cluster.reachable
        ? cluster.pods.problemCount + nodeProblems.length + workloadProblems.length + certProblems.length : 0
    readonly property bool hasDetails: problemCount > 0 || events.length > 0
    property bool expanded: cluster.severity === "error" || cluster.severity === "warning"
    property bool eventsExpanded: false
    readonly property bool production: root.isProduction(cluster.name)
    readonly property string color: root.contextColor(cluster.name)

    spacing: 0

    PlasmaComponents3.ItemDelegate {
        Layout.fillWidth: true
        highlighted: delegate.cluster.isCurrent
        onClicked: if (delegate.hasDetails) delegate.expanded = !delegate.expanded

        // Optional per-context color as a stripe on the left edge.
        Rectangle {
            visible: delegate.color !== ""
            color: delegate.color
            width: Math.round(Kirigami.Units.smallSpacing * 0.75)
            anchors {
                left: parent.left
                top: parent.top
                bottom: parent.bottom
            }
        }

        contentItem: RowLayout {
            spacing: Kirigami.Units.smallSpacing

            Rectangle {
                Layout.alignment: Qt.AlignVCenter
                implicitWidth: Kirigami.Units.gridUnit * 0.7
                implicitHeight: implicitWidth
                radius: width / 2
                color: root.severityColor(delegate.cluster.severity)
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                RowLayout {
                    Layout.fillWidth: true
                    PlasmaComponents3.Label {
                        Layout.fillWidth: true
                        text: delegate.cluster.name
                        textFormat: Text.PlainText
                        font.bold: delegate.cluster.isCurrent
                        elide: Text.ElideRight
                    }
                    PlasmaComponents3.Label {
                        visible: delegate.production
                        text: i18n("prod")
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.negativeTextColor
                    }
                }

                PlasmaComponents3.Label {
                    Layout.fillWidth: true
                    font: Kirigami.Theme.smallFont
                    opacity: 0.8
                    elide: Text.ElideRight
                    maximumLineCount: 2
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    text: {
                        const c = delegate.cluster;
                        if (!c.reachable) {
                            return c.error;
                        }
                        const parts = [
                            i18n("%1/%2 nodes ready", c.nodes.ready, c.nodes.total),
                            i18n("%1/%2 pods running", c.pods.running, c.pods.total)
                        ];
                        if (delegate.problemCount > 0) {
                            parts.push(i18np("1 problem", "%1 problems", delegate.problemCount));
                        }
                        if (c.usage) {
                            parts.push(i18n("CPU %1%", c.usage.cpu), i18n("RAM %1%", c.usage.memory));
                        }
                        if (c.latencyMs !== null) {
                            parts.push(i18n("%1 ms", c.latencyMs));
                        }
                        if (c.namespaceFiltered) {
                            parts.push(i18n("only ns: %1", c.namespace));
                        } else if (c.namespace !== "default") {
                            parts.push(i18n("ns: %1", c.namespace));
                        }
                        return parts.join("  ·  ");
                    }
                }
            }

            PlasmaComponents3.ToolButton {
                visible: !delegate.cluster.isCurrent
                icon.name: "go-jump"
                onClicked: root.useContext(delegate.cluster.name)
                PlasmaComponents3.ToolTip.text: i18n("Switch to this context")
                PlasmaComponents3.ToolTip.visible: hovered
                Accessible.name: i18n("Switch to this context")
            }

            PlasmaComponents3.ToolButton {
                visible: root.status !== null && root.status.k9s !== "" && delegate.cluster.reachable
                icon.name: "utilities-terminal"
                onClicked: root.openK9s(delegate.cluster.name)
                PlasmaComponents3.ToolTip.text: i18n("Open k9s")
                PlasmaComponents3.ToolTip.visible: hovered
                Accessible.name: i18n("Open k9s")
            }

            Kirigami.Icon {
                visible: delegate.hasDetails
                implicitWidth: Kirigami.Units.iconSizes.small
                implicitHeight: implicitWidth
                source: delegate.expanded ? "arrow-up" : "arrow-down"
            }
        }
    }

    // Problems: certificates, nodes, workloads, pods (each list already sorted worst-first by the helper).
    ColumnLayout {
        Layout.fillWidth: true
        Layout.leftMargin: Kirigami.Units.gridUnit
        visible: delegate.expanded && delegate.hasDetails
        spacing: 0

        Repeater {
            model: delegate.certProblems
            delegate: ProblemRow {
                Layout.fillWidth: true
                severity: modelData.severity
                title: modelData.kind === "client" ? i18n("Client certificate") : i18n("API server certificate")
                detail: modelData.daysLeft < 0
                    ? i18n("expired %1", Qt.formatDate(new Date(modelData.expires), Qt.locale().dateFormat(Locale.ShortFormat)))
                    : i18n("expires in %1 (%2)", root.formatDays(modelData.daysLeft),
                           Qt.formatDate(new Date(modelData.expires), Qt.locale().dateFormat(Locale.ShortFormat)))
            }
        }

        Repeater {
            model: delegate.nodeProblems
            delegate: ProblemRow {
                Layout.fillWidth: true
                severity: modelData.severity
                title: i18n("node %1", modelData.name)
                detail: modelData.reasons.join(", ") + (modelData.since !== null ? "  ·  " + root.formatAge(modelData.since) : "")
                actions: [
                    { icon: "documentinfo", tip: i18n("Describe node"), run: () => root.describeNode(delegate.cluster.name, modelData.name) }
                ]
            }
        }

        Repeater {
            model: delegate.workloadProblems
            delegate: ProblemRow {
                Layout.fillWidth: true
                severity: modelData.severity
                title: modelData.kind + " " + modelData.namespace + "/" + modelData.name
                detail: i18n("%1/%2 ready", modelData.ready, modelData.desired)
                    + (modelData.reason !== "Unavailable" && modelData.reason !== "NotReady" ? "  ·  " + modelData.reason : "")
                    + "  ·  " + root.formatAge(modelData.since)
                actions: [
                    { icon: "documentinfo", tip: i18n("Describe"), run: () => root.describeObject(delegate.cluster.name, modelData.namespace, modelData.kind, modelData.name) }
                ]
            }
        }

        Repeater {
            model: delegate.podProblems
            delegate: ProblemRow {
                Layout.fillWidth: true
                severity: modelData.severity
                title: modelData.namespace + "/" + modelData.name
                detail: modelData.reason
                    + (modelData.restarts > 0 ? "  ·  " + i18np("1 restart", "%1 restarts", modelData.restarts) : "")
                    + "  ·  " + root.formatAge(modelData.age)
                actions: [
                    { icon: "view-list-text", tip: i18n("Follow logs"), run: () => root.openPodLogs(delegate.cluster.name, modelData.namespace, modelData.name) },
                    { icon: "documentinfo", tip: i18n("Describe pod"), run: () => root.describePod(delegate.cluster.name, modelData.namespace, modelData.name) }
                ]
            }
        }

        PlasmaComponents3.Label {
            visible: delegate.hiddenPods > 0
            Layout.leftMargin: Kirigami.Units.gridUnit
            font: Kirigami.Theme.smallFont
            opacity: 0.7
            text: i18np("and 1 more pod", "and %1 more pods", delegate.hiddenPods)
        }

        // Recent Warning events, collapsed by default.
        PlasmaComponents3.ItemDelegate {
            Layout.fillWidth: true
            visible: delegate.events.length > 0
            onClicked: delegate.eventsExpanded = !delegate.eventsExpanded
            contentItem: RowLayout {
                Kirigami.Icon {
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: implicitWidth
                    source: delegate.eventsExpanded ? "arrow-down" : "arrow-right"
                }
                PlasmaComponents3.Label {
                    Layout.fillWidth: true
                    font: Kirigami.Theme.smallFont
                    text: i18np("1 warning event in the last %2", "%1 warning events in the last %2",
                                delegate.cluster.events ? delegate.cluster.events.total : 0, root.formatAge(root.cfg.eventsWindowMinutes * 60))
                }
            }
        }

        Repeater {
            model: delegate.eventsExpanded ? delegate.events : []
            delegate: ColumnLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.gridUnit
                Layout.bottomMargin: Kirigami.Units.smallSpacing
                spacing: 0
                PlasmaComponents3.Label {
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    textFormat: Text.PlainText
                    text: modelData.namespace + "/" + modelData.object
                }
                PlasmaComponents3.Label {
                    Layout.fillWidth: true
                    font: Kirigami.Theme.smallFont
                    color: Kirigami.Theme.neutralTextColor
                    textFormat: Text.PlainText
                    text: modelData.reason + (modelData.count > 1 ? "  ·  ×" + modelData.count : "") + "  ·  " + root.formatAge(modelData.age)
                }
                PlasmaComponents3.Label {
                    Layout.fillWidth: true
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    text: modelData.message
                }
            }
        }
    }
}
