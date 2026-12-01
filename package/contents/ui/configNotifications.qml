// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM

KCM.SimpleKCM {
    property alias cfg_notificationsEnabled: notifyEnabled.checked
    property alias cfg_notifyWarnings: warnings.checked
    property alias cfg_notifyRecovery: recovery.checked

    Kirigami.FormLayout {
        QQC2.CheckBox {
            id: notifyEnabled
            Kirigami.FormData.label: i18n("Notifications:")
            text: i18n("Notify about new problems")
        }
        QQC2.CheckBox {
            id: warnings
            enabled: notifyEnabled.checked
            text: i18n("Also about warnings (not only errors)")
        }
        QQC2.CheckBox {
            id: recovery
            enabled: notifyEnabled.checked
            text: i18n("When a cluster is healthy again")
        }
        QQC2.Label {
            Layout.maximumWidth: Kirigami.Units.gridUnit * 22
            wrapMode: Text.Wrap
            font: Kirigami.Theme.smallFont
            text: i18n("At most one notification per cluster and refresh. Unreachable clusters are reported only when they are treated as errors (General settings) or warnings are enabled here. Production contexts use critical urgency.")
        }
    }
}
