// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasma5support as P5Support
import org.kde.kirigami as Kirigami
import org.kde.notification

PlasmoidItem {
    id: root

    // Last document from the helper (see contents/code/k8s_status.py), null before the first run.
    property var status: null
    property string lastError: ""
    // Error of the last context/namespace switch, shown until dismissed or the next action.
    property string actionError: ""
    property bool busy: false
    property bool refreshPending: false
    property date lastUpdate
    property var callbacks: ({})

    readonly property string helperPath: decodeURIComponent(Qt.resolvedUrl("../code/k8s_status.py").toString().replace(/^file:\/\//, ""))
    readonly property var cfg: Plasmoid.configuration
    readonly property var clusters: status && status.clusters ? status.clusters : []
    readonly property string currentContext: status ? status.currentContext : ""
    readonly property var currentCluster: {
        for (let i = 0; i < clusters.length; i++) {
            if (clusters[i].isCurrent) {
                return clusters[i];
            }
        }
        return null;
    }
    readonly property string severity: lastError !== "" || (status && status.error) ? "error" : (status ? status.severity : "unknown")
    readonly property bool currentIsProduction: isProduction(currentContext)

    Plasmoid.icon: Qt.resolvedUrl("../icons/k8s-status.svg")
    Plasmoid.status: severity === "error" || severity === "warning" ? PlasmaCore.Types.NeedsAttentionStatus : PlasmaCore.Types.ActiveStatus

    toolTipMainText: currentContext !== "" ? i18n("Kubernetes: %1", currentContext) : i18n("Kubernetes Cluster Status")
    toolTipSubText: summaryText()

    compactRepresentation: CompactRepresentation {}
    fullRepresentation: FullRepresentation {}

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Refresh")
            icon.name: "view-refresh"
            onTriggered: root.refresh()
        }
    ]

    function severityColor(sev) {
        switch (sev) {
        case "ok": return Kirigami.Theme.positiveTextColor;
        case "warning": return Kirigami.Theme.neutralTextColor;
        case "error": return Kirigami.Theme.negativeTextColor;
        default: return Kirigami.Theme.disabledTextColor;
        }
    }

    function isProduction(context) {
        if (!context || !cfg.productionPattern) {
            return false;
        }
        try {
            return new RegExp(cfg.productionPattern, "i").test(context);
        } catch (e) {
            return false;
        }
    }

    function summaryText() {
        if (lastError !== "") {
            return lastError;
        }
        if (!status) {
            return i18n("Checking clusters...");
        }
        if (status.error) {
            return status.error;
        }
        const counts = { ok: 0, warning: 0, error: 0, offline: 0 };
        clusters.forEach(c => counts[c.severity] = (counts[c.severity] || 0) + 1);
        const parts = [];
        if (counts.error) parts.push(i18np("1 cluster with errors", "%1 clusters with errors", counts.error));
        if (counts.warning) parts.push(i18np("1 cluster with warnings", "%1 clusters with warnings", counts.warning));
        if (counts.ok) parts.push(i18np("1 cluster healthy", "%1 clusters healthy", counts.ok));
        if (counts.offline) parts.push(i18np("1 cluster unreachable", "%1 clusters unreachable", counts.offline));
        return parts.length ? parts.join("\n") : i18n("No contexts found in kubeconfig");
    }

    function formatAge(seconds) {
        if (seconds === null || seconds === undefined) return "";
        if (seconds < 60) return i18nc("age in seconds", "%1s", seconds);
        if (seconds < 3600) return i18nc("age in minutes", "%1m", Math.floor(seconds / 60));
        if (seconds < 86400) return i18nc("age in hours", "%1h", Math.floor(seconds / 3600));
        return i18nc("age in days", "%1d", Math.floor(seconds / 86400));
    }

    // Single-quote a string for /bin/sh.
    function shq(s) {
        return "'" + String(s).replace(/'/g, "'\\''") + "'";
    }

    function helperCommand(args) {
        let cmd = "python3 " + shq(helperPath) + " --kubectl " + shq(cfg.kubectlPath || "kubectl")
            + " --timeout " + Math.max(1, cfg.requestTimeout);
        if (cfg.kubeconfig) {
            cmd += " --kubeconfig " + shq(cfg.kubeconfig);
        }
        return cmd + " " + args.map(shq).join(" ");
    }

    function run(cmd, callback) {
        // The executable engine keys sources by command line; a counter keeps them unique.
        const source = cmd + " #" + (++runCounter);
        callbacks[source] = callback;
        executable.connectSource(source);
    }
    property int runCounter: 0

    function refresh() {
        if (busy) {
            // Re-run once the current refresh ends: it may have read the kubeconfig before an action changed it.
            refreshPending = true;
            return;
        }
        busy = true;
        refreshPending = false;
        const args = ["status", "--pending-grace", String(Math.max(0, cfg.pendingGraceMinutes) * 60),
            "--instance", String(Plasmoid.id),
            "--cert-warn-days", String(Math.max(1, cfg.certWarnDays)),
            "--events-window", String(cfg.showEvents ? Math.max(1, cfg.eventsWindowMinutes) * 60 : 0)];
        if (cfg.notifyWarnings) {
            args.push("--notify-warnings");
        }
        if (!cfg.notifyRecovery) {
            args.push("--no-recovery");
        }
        if (cfg.contexts) {
            args.push("--contexts", cfg.contexts);
        }
        if (cfg.unreachableIsError) {
            args.push("--unreachable-is-error");
        }
        if (cfg.currentNamespaceOnly) {
            args.push("--current-namespace-only");
        }
        if (cfg.showResources) {
            args.push("--resource-warn-percent", String(Math.max(0, cfg.resourceWarnPercent)));
        } else {
            args.push("--no-metrics");
        }
        run(helperCommand(args), (code, stdout, stderr) => {
            busy = false;
            lastUpdate = new Date();
            if (refreshPending) {
                Qt.callLater(refresh);
            }
            try {
                status = JSON.parse(stdout);
                lastError = "";
                if (cfg.notificationsEnabled) {
                    (status.notifications || []).forEach(n => notify(n));
                }
            } catch (e) {
                lastError = stderr.trim() !== "" ? stderr.trim().split("\n").pop() : i18n("Helper failed (exit code %1)", code);
            }
        });
    }

    function runAction(args) {
        run(helperCommand(args), (code, stdout, stderr) => {
            try {
                const res = JSON.parse(stdout);
                actionError = res.ok ? "" : res.error;
            } catch (e) {
                actionError = stderr.trim() || i18n("Helper failed (exit code %1)", code);
            }
            refreshTimer.restart();
            refresh();
        });
    }

    function notify(n) {
        let title;
        let icon = "dialog-warning";
        let urgency = Notification.NormalUrgency;
        if (n.kind === "unreachable") {
            title = i18n("%1 is unreachable", n.context);
            icon = "network-disconnect";
        } else if (n.kind === "recovered") {
            title = i18n("%1 is healthy again", n.context);
            icon = "dialog-ok";
            urgency = Notification.LowUrgency;
        } else {
            title = i18np("%2: 1 new problem", "%2: %1 new problems", n.count, n.context);
        }
        if (n.severity === "error") {
            icon = n.kind === "unreachable" ? icon : "dialog-error";
            urgency = isProduction(n.context) ? Notification.CriticalUrgency : Notification.HighUrgency;
        }
        const note = notificationComponent.createObject(root, {
            title: title,
            text: n.text,
            iconName: icon,
            urgency: urgency
        });
        note.sendEvent();
    }

    // "name=color" pairs, one per line or comma-separated.
    readonly property var contextColors: {
        const map = {};
        String(cfg.contextColors || "").split(/[\n,]/).forEach(line => {
            const i = line.indexOf("=");
            if (i > 0) {
                map[line.slice(0, i).trim()] = line.slice(i + 1).trim();
            }
        });
        return map;
    }

    function contextColor(context) {
        return contextColors[context] || "";
    }

    function formatDays(days) {
        if (days < 0) return i18n("expired");
        return i18np("1 day", "%1 days", days);
    }

    function useContext(context) {
        runAction(["use-context", context]);
    }

    function setNamespace(context, namespace) {
        runAction(["set-namespace", context, namespace]);
    }

    // "KUBECONFIG=... " prefix for terminal commands when the settings name kubeconfig files
    // (the helper expands directories and globs and reports the resulting list).
    function kubeconfigEnv() {
        return status && status.kubeconfig ? "KUBECONFIG=" + shq(status.kubeconfig) + " " : "";
    }

    // kubectl command line (as a shell string) for the given context.
    function kubectlFor(context) {
        return kubeconfigEnv() + shq(status && status.kubectl ? status.kubectl : (cfg.kubectlPath || "kubectl"))
            + " --context " + shq(context);
    }

    // Run a shell command in a terminal window that stays open afterwards.
    function openInTerminal(shellCmd) {
        const inner = shellCmd + "; exec \"${SHELL:-bash}\"";
        const cmd = (cfg.terminalCommand || "konsole -e") + " bash -c " + shq(inner);
        run("setsid -f " + cmd + " >/dev/null 2>&1", () => {});
    }

    function openK9s(context) {
        openInTerminal(kubeconfigEnv() + shq(status.k9s) + " --context " + shq(context));
    }

    function openPodLogs(context, namespace, pod) {
        openInTerminal(kubectlFor(context) + " -n " + shq(namespace) + " logs -f --all-containers --tail=200 " + shq(pod));
    }

    function describePod(context, namespace, pod) {
        openInTerminal(kubectlFor(context) + " -n " + shq(namespace) + " describe pod " + shq(pod) + " | less -R");
    }

    function describeObject(context, namespace, kind, name) {
        openInTerminal(kubectlFor(context) + " -n " + shq(namespace) + " describe " + shq(kind.toLowerCase()) + " " + shq(name) + " | less -R");
    }

    function describeNode(context, node) {
        openInTerminal(kubectlFor(context) + " describe node " + shq(node) + " | less -R");
    }

    Component {
        id: notificationComponent
        Notification {
            componentName: "plasma_workspace"
            eventId: "notification"
            autoDelete: true
        }
    }

    P5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: (source, data) => {
            disconnectSource(source);
            const cb = root.callbacks[source];
            delete root.callbacks[source];
            if (cb) {
                cb(data["exit code"], data["stdout"] || "", data["stderr"] || "");
            }
        }
    }

    Timer {
        id: refreshTimer
        interval: Math.max(5, root.cfg.refreshInterval) * 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.refresh()
    }

    onExpandedChanged: {
        if (root.expanded) {
            refresh();
        }
    }

    Connections {
        target: Plasmoid.configuration
        function onValueChanged() {
            refreshTimer.restart();
            root.refresh();
        }
    }
}
