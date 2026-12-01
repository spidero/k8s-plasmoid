# Kubernetes Cluster Status

A KDE Plasma 6 widget that shows the health of **all your Kubernetes clusters at a glance** and gets you
to the right place in one click.

![Overview](screenshots/overview.png)

## Features

- **Every context in your kubeconfig**, checked in parallel. Clusters with problems are listed first,
  unreachable ones (a stopped kind or minikube) are shown in grey instead of raising an alarm.
- **Panel icon with a health badge** (green / orange / red) and, optionally, the current context and namespace
  next to it.
- **Nodes:** NotReady, memory/disk/PID pressure, cordoned nodes.
- **Pods that need attention:** CrashLoopBackOff, ImagePullBackOff, OOMKilled, Failed, Unknown, pods stuck in
  Pending or not ready for longer than a grace period, with restart counts and age.
- **Switch context and namespace** from the popup.
- **Production guard:** contexts matching a regular expression (default `prod`) are highlighted in red, in the
  panel and in the popup.
- **Quick actions in your terminal:** open [k9s](https://k9scli.io/) for a cluster, follow pod logs,
  describe a pod or node.
- Read-only: the widget never changes anything in your clusters (only the current context/namespace in kubeconfig).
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
| Kubeconfig / kubectl / request timeout | default / `kubectl` / 5 s | |
| Terminal command | `konsole -e` | e.g. `kitty`, `alacritty -e`, `gnome-terminal --` |

## How it works

The QML part runs `contents/code/k8s_status.py`, which calls `kubectl get nodes`, `kubectl get pods -A`
(and `kubectl get namespaces` for the current context) for each context in parallel, analyses the result and
prints a small JSON document. On very large clusters `get pods -A` can be heavy: raise the refresh interval or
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
