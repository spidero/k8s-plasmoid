// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM

KCM.SimpleKCM {
    property alias cfg_refreshInterval: refreshInterval.value
    property alias cfg_requestTimeout: requestTimeout.value
    property alias cfg_pendingGraceMinutes: pendingGrace.value
    property alias cfg_contexts: contexts.text
    property alias cfg_kubeconfig: kubeconfig.text
    property alias cfg_kubectlPath: kubectlPath.text
    property alias cfg_unreachableIsError: unreachableIsError.checked
    property alias cfg_showContextInPanel: showContextInPanel.checked
    property alias cfg_productionPattern: productionPattern.text
    property alias cfg_terminalCommand: terminalCommand.text
    property alias cfg_contextColors: contextColors.text
    property alias cfg_certWarnDays: certWarnDays.value
    property alias cfg_showEvents: showEvents.checked
    property alias cfg_eventsWindowMinutes: eventsWindow.value
    property alias cfg_currentNamespaceOnly: currentNamespaceOnly.checked
    property alias cfg_showResources: showResources.checked
    property alias cfg_resourceWarnPercent: resourceWarnPercent.value

    Kirigami.FormLayout {
        QQC2.SpinBox {
            id: refreshInterval
            Kirigami.FormData.label: i18n("Refresh every (seconds):")
            from: 5
            to: 3600
        }

        QQC2.TextField {
            id: contexts
            Kirigami.FormData.label: i18n("Contexts to monitor:")
            placeholderText: i18n("all contexts")
            QQC2.ToolTip.text: i18n("Comma-separated context names. Leave empty to monitor every context in the kubeconfig.")
            QQC2.ToolTip.visible: hovered
        }

        QQC2.CheckBox {
            id: unreachableIsError
            text: i18n("Treat unreachable clusters as errors")
        }

        QQC2.SpinBox {
            id: certWarnDays
            Kirigami.FormData.label: i18n("Warn before certificates expire (days):")
            from: 1
            to: 365
        }

        RowLayout {
            Kirigami.FormData.label: i18n("Warning events:")
            QQC2.CheckBox {
                id: showEvents
                text: i18n("Show from the last")
            }
            QQC2.SpinBox {
                id: eventsWindow
                enabled: showEvents.checked
                from: 5
                to: 1440
            }
            QQC2.Label {
                text: i18n("minutes")
            }
        }

        QQC2.CheckBox {
            id: currentNamespaceOnly
            Kirigami.FormData.label: i18n("Current context:")
            text: i18n("Only show problems from its namespace")
        }

        RowLayout {
            Kirigami.FormData.label: i18n("Node usage:")
            QQC2.CheckBox {
                id: showResources
                text: i18n("Show CPU and memory, warn above")
                QQC2.ToolTip.text: i18n("Needs metrics-server in the cluster. Set the threshold to 0 to never warn.")
                QQC2.ToolTip.visible: hovered
            }
            QQC2.SpinBox {
                id: resourceWarnPercent
                enabled: showResources.checked
                from: 0
                to: 100
            }
            QQC2.Label {
                text: i18n("%")
            }
        }

        QQC2.SpinBox {
            id: pendingGrace
            Kirigami.FormData.label: i18n("Report Pending pods after (minutes):")
            from: 0
            to: 1440
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.CheckBox {
            id: showContextInPanel
            Kirigami.FormData.label: i18n("Panel:")
            text: i18n("Show the current context next to the icon")
        }

        QQC2.TextField {
            id: productionPattern
            Kirigami.FormData.label: i18n("Production contexts (regex):")
            placeholderText: i18n("e.g. prod|live")
            QQC2.ToolTip.text: i18n("Contexts matching this case-insensitive regular expression are highlighted in red.")
            QQC2.ToolTip.visible: hovered
        }

        QQC2.TextArea {
            id: contextColors
            Kirigami.FormData.label: i18n("Context colors:")
            Layout.preferredWidth: Kirigami.Units.gridUnit * 16
            Layout.preferredHeight: Kirigami.Units.gridUnit * 4
            placeholderText: i18n("one per line, e.g.\nprod-eu=#da4453\nstaging=orange")
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.TextField {
            id: kubeconfig
            Kirigami.FormData.label: i18n("Kubeconfig:")
            Layout.preferredWidth: Kirigami.Units.gridUnit * 16
            placeholderText: i18n("KUBECONFIG or ~/.kube/config")
            QQC2.ToolTip.text: i18n("One or more files separated by \":\", like KUBECONFIG. A directory means all files in it; patterns such as ~/.kube/configs/*.yaml work too.")
            QQC2.ToolTip.visible: hovered
        }

        QQC2.TextField {
            id: kubectlPath
            Kirigami.FormData.label: i18n("kubectl:")
        }

        QQC2.SpinBox {
            id: requestTimeout
            Kirigami.FormData.label: i18n("Request timeout (seconds):")
            from: 1
            to: 60
        }

        QQC2.TextField {
            id: terminalCommand
            Kirigami.FormData.label: i18n("Terminal command:")
            QQC2.ToolTip.text: i18n("Command that runs a program in a terminal, e.g. \"konsole -e\", \"kitty\" or \"alacritty -e\".")
            QQC2.ToolTip.visible: hovered
        }
    }
}
