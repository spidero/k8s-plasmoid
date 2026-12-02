# Kubernetes Cluster Status

A KDE Plasma 6 widget that shows the health of **all your Kubernetes clusters at a glance** and gets you
to the right place in one click.

![Overview](screenshots/overview.png)

## Features

- **Every context in your kubeconfig**, checked in parallel. Clusters with problems are listed first,
  unreachable ones (a stopped kind or minikube) are shown in grey instead of raising an alarm.
- **Panel icon with a health badge** (green / orange / red) and, optionally, the current context and namespace
  next to it (when the widget is placed directly on a panel; in the system tray only the icon is shown).
- **Nodes:** NotReady, memory/disk/PID pressure, cordoned nodes, and CPU/memory usage from metrics-server
  (cluster total in the list, a warning for nodes above 90% by default).
- **Pods that need attention:** CrashLoopBackOff, ImagePullBackOff, OOMKilled, Failed, Unknown, pods stuck in
  Pending or not ready for longer than a grace period, with restart counts and age.
- **Workloads:** Deployments, StatefulSets and DaemonSets with missing replicas for longer than the grace period
  (rollouts in progress are ignored), and deployments that exceeded their progress deadline.
- **Certificate expiry:** the client certificate from your kubeconfig and the API server certificate, with a warning
  30 days before (configurable) and an error in the last week.
- **Recent Warning events** (last hour by default), grouped by object and reason.
- **Desktop notifications** about new problems and recoveries: at most one per cluster and refresh, critical urgency
  for production contexts, quiet for stopped local clusters.
- **Switch context and namespace** from the popup, with a searchable namespace list. A filter button limits
  the current context to its namespace (other clusters stay fully monitored).
- **Context colors:** give each context its own color (for example red for production, orange for staging).
- **Production guard:** contexts matching a regular expression (default `prod`) are highlighted in red, in the
  panel and in the popup.
- **Quick actions in your terminal:** open [k9s](https://k9scli.io/) for a cluster, follow pod logs,
  describe a pod or node.
- Read-only: the widget never changes anything in your clusters (only the current context/namespace in kubeconfig).
- **Several kubeconfig files:** a `:`-separated list like `KUBECONFIG`, a directory or a pattern such as
  `~/.kube/configs/*.yaml`.
- Works with any kubeconfig authentication (certificates, tokens, OIDC and exec plugins), because it uses `kubectl`.
- English and Polish.

## Requirements

- KDE Plasma 6
- `kubectl` and a kubeconfig (`KUBECONFIG` or `~/.kube/config`)
- `python3` (standard library only)
- optional: `k9s`, `konsole` (or any terminal, configurable)

`kubectl` and `k9s` are also found in `~/.local/bin`, `~/.rd/bin` (Rancher Desktop), `~/.krew/bin`,
`/usr/local/bin`, `/snap/bin` and Homebrew, even when the Plasma session has a shorter `PATH`.

## Installation

From the [KDE Store](https://store.kde.org/p/2383280): right-click the panel, *Add Widgets...*,
*Get New Widgets...*, search for "Kubernetes Cluster Status".

From a release: download the `.plasmoid` file from
[Releases](https://github.com/spidero/k8s-plasmoid/releases) and run

```sh
kpackagetool6 -t Plasma/Applet -i kubernetes-cluster-status-*.plasmoid
```

From source:

```sh
git clone https://github.com/spidero/k8s-plasmoid.git
cd k8s-plasmoid
tools/install.sh
```

## Settings

| Setting | Default | |
|---|---|---|
| Refresh every | 30 s | the popup also refreshes when opened; middle-click the icon to refresh |
| Contexts to monitor | all | comma-separated list |
| Treat unreachable clusters as errors | off | turn on for clusters that must always be up |
| Report Pending pods after | 5 min | also used for pods that are running but not ready |
| Show the current context next to the icon | on | horizontal panels |
| Production contexts (regex) | `prod` | case-insensitive |
| Kubeconfig / kubectl / request timeout | default / `kubectl` / 5 s | kubeconfig: files separated by `:`, directories and globs allowed |
| Current context: only problems from its namespace | off | also the filter button next to the namespace |
| Node usage: show CPU and memory, warn above | on, 90% | needs metrics-server; 0 = never warn |
| Terminal command | `konsole -e` | e.g. `kitty`, `alacritty -e`, `gnome-terminal --` |
| Context colors | none | one `context=color` per line, e.g. `prod-eu=#da4453` |
| Warn before certificates expire | 30 days | |
| Warning events | last 60 min | can be turned off |
| Notifications | errors and recoveries | optionally warnings too |

## How it works

The QML part runs `contents/code/k8s_status.py`, which calls `kubectl get nodes`, `get pods -A`,
`get deployments,statefulsets,daemonsets -A`, `get events -A --field-selector type=Warning`,
`get --raw /apis/metrics.k8s.io/v1beta1/nodes` (and `get namespaces` for the current context) for each context in parallel, analyses the result and prints a small JSON document.
The API server certificate is read with a TLS handshake (no request is sent) and cached for 6 hours. A small state
file in `~/.cache/k8s-plasmoid/` remembers what was already reported, so notifications only cover new problems. On very large clusters `get pods -A` can be heavy: raise the refresh interval or
limit the monitored contexts.

## Development

```sh
python3 -m unittest discover -s tests   # helper tests
python3 tools/i18n.py extract           # po/template.pot
python3 tools/i18n.py update            # add new strings to po/*.po
python3 tools/i18n.py check             # fails on missing translations
tools/build.sh                          # dist/*.plasmoid
plasmawindowed io.github.spidero.k8sclusterstatus   # run the installed widget in a window
```

`tools/demo-kubectl` is a fake `kubectl` with made-up clusters; set it as *kubectl* in the settings to see
every state without a real cluster (used for the screenshots).

## Support

Kubernetes Cluster Status is free and open source. If it saves you a few `kubectl` commands a day, you can
support its development:

- [GitHub Sponsors](https://github.com/sponsors/spidero)
- [PayPal](https://paypal.me/spidero)

Support is a voluntary donation and does not buy features or priority. Bug reports and ideas are welcome in
[Issues](https://github.com/spidero/k8s-plasmoid/issues).

## License

GPL-3.0-or-later. Kubernetes is a registered trademark of The Linux Foundation; this project is not affiliated
with or endorsed by it.
