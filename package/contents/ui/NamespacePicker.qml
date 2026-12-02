// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PlasmaComponents3
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami

// Button showing the namespace of the current context; opens a searchable list of namespaces.
PlasmaComponents3.Button {
    id: picker

    property var namespaces: []
    property string current: ""
    signal picked(string namespace)

    // Namespace just picked by the user, shown until the helper reports it (or the switch fails).
    property string pending: ""
    readonly property string shown: pending || current
    onCurrentChanged: if (current === pending) pending = ""

    function clearPending() {
        pending = "";
    }

    readonly property var filtered: {
        const q = search.text.trim().toLowerCase();
        if (q === "") {
            return namespaces;
        }
        // Names starting with the query first, then the ones containing it.
        const starts = namespaces.filter(n => n.toLowerCase().startsWith(q));
        return starts.concat(namespaces.filter(n => !n.toLowerCase().startsWith(q) && n.toLowerCase().includes(q)));
    }

    function choose(ns) {
        popup.close();
        if (ns && ns !== shown) {
            pending = ns;
            picked(ns);
        }
    }

    text: shown
    contentItem: RowLayout {
        spacing: Kirigami.Units.smallSpacing
        PlasmaComponents3.Label {
            Layout.fillWidth: true
            text: picker.shown
            textFormat: Text.PlainText
            elide: Text.ElideRight
        }
        Kirigami.Icon {
            // Arrow on the right, like a combo box.
            source: "go-down-symbolic"
            implicitWidth: Kirigami.Units.iconSizes.small
            implicitHeight: implicitWidth
        }
    }
    onClicked: popup.opened ? popup.close() : popup.open()
    Accessible.name: i18n("Namespace: %1", shown)

    PlasmaComponents3.Popup {
        id: popup
        y: picker.height
        width: Math.max(picker.width, Kirigami.Units.gridUnit * 14)
        padding: Kirigami.Units.smallSpacing
        onOpened: {
            search.text = "";
            list.currentIndex = Math.max(0, picker.filtered.indexOf(picker.shown));
            list.positionViewAtIndex(list.currentIndex, ListView.Center);
            search.forceActiveFocus();
        }

        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing

            PlasmaExtras.SearchField {
                id: search
                Layout.fillWidth: true
                placeholderText: i18n("Search namespaces...")
                onTextChanged: list.currentIndex = 0
                Keys.onDownPressed: list.incrementCurrentIndex()
                Keys.onUpPressed: list.decrementCurrentIndex()
                Keys.onReturnPressed: picker.choose(picker.filtered[list.currentIndex])
                Keys.onEnterPressed: picker.choose(picker.filtered[list.currentIndex])
                Keys.onEscapePressed: popup.close()
            }

            PlasmaComponents3.ScrollView {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(list.contentHeight, Kirigami.Units.gridUnit * 14)

                contentItem: ListView {
                    id: list
                    model: picker.filtered
                    clip: true
                    highlightMoveDuration: 0
                    keyNavigationEnabled: true
                    delegate: PlasmaComponents3.ItemDelegate {
                        required property string modelData
                        required property int index
                        width: ListView.view.width
                        text: modelData
                        font.bold: modelData === picker.shown
                        highlighted: ListView.isCurrentItem
                        onClicked: picker.choose(modelData)
                        onHoveredChanged: if (hovered) list.currentIndex = index
                    }
                }
            }

            PlasmaComponents3.Label {
                Layout.fillWidth: true
                visible: picker.filtered.length === 0
                horizontalAlignment: Text.AlignHCenter
                opacity: 0.7
                text: i18n("No matching namespaces")
            }
        }
    }
}
