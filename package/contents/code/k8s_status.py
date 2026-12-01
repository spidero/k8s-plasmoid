#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend helper for the Kubernetes Cluster Status plasmoid.

Runs kubectl (so every kubeconfig auth method keeps working) and prints a
compact JSON document the QML side can render directly.

Commands:
  status        health summary of all (or selected) contexts
  use-context   switch the current kubeconfig context
  set-namespace set the namespace of a context
"""

import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

SCHEMA_VERSION = 1

# Container "waiting" reasons that mean something is wrong (not just starting).
BAD_WAITING_REASONS = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "ErrImageNeverPull",
    "InvalidImageName",
    "CreateContainerConfigError",
    "CreateContainerError",
    "RunContainerError",
    "PreCreateHookError",
    "PostStartHookError",
}

# Node conditions that are bad when their status is "True".
NODE_PRESSURE_CONDITIONS = ("MemoryPressure", "DiskPressure", "PIDPressure", "NetworkUnavailable")

# "offline" = context not reachable (e.g. a stopped local cluster); ranked between ok and warning
# unless --unreachable-is-error is given.
SEVERITY_ORDER = {"ok": 0, "offline": 1, "warning": 2, "error": 3}
# Display order: problems first, then healthy clusters, unreachable ones last.
LIST_ORDER = {"error": 0, "warning": 1, "ok": 2, "offline": 3}


# Places where kubectl, k9s and kubeconfig exec plugins (kubelogin, gke-gcloud-auth-plugin, ...) usually live.
# plasmashell often has a shorter PATH than an interactive shell, so they are appended to PATH.
EXTRA_PATH_DIRS = ["~/.local/bin", "~/bin", "~/.rd/bin", "~/.krew/bin", "~/go/bin", "/usr/local/bin",
                   "/snap/bin", "/home/linuxbrew/.linuxbrew/bin", "/opt/homebrew/bin"]


class KubectlError(Exception):
    pass


def extend_path():
    parts = os.environ.get("PATH", "").split(os.pathsep)
    for d in EXTRA_PATH_DIRS:
        d = os.path.expanduser(d)
        if d not in parts and os.path.isdir(d):
            parts.append(d)
    os.environ["PATH"] = os.pathsep.join(p for p in parts if p)


def find_tool(name):
    """Absolute path of a tool (after extend_path), or '' when missing."""
    return shutil.which(os.path.expanduser(name)) or ""


def run_kubectl(args, kubectl="kubectl", kubeconfig=None, timeout=15):
    """Run kubectl and return stdout; raise KubectlError with a short message on failure."""
    cmd = [kubectl]
    if kubeconfig:
        cmd += ["--kubeconfig", kubeconfig]
    cmd += args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise KubectlError("kubectl not found in PATH")
    except subprocess.TimeoutExpired:
        raise KubectlError("timed out after %ds" % timeout)
    if proc.returncode != 0:
        raise KubectlError(short_error(proc.stderr) or "kubectl exited with code %d" % proc.returncode)
    return proc.stdout


def short_error(stderr):
    """Keep the most useful line of a kubectl error message."""
    lines = [l.strip() for l in (stderr or "").splitlines() if l.strip()]
    if not lines:
        return ""
    # kubectl prints e.g. 'E1201 ... memcache.go ...' noise first; the last line is the summary.
    msg = lines[-1]
    if msg.startswith("error: "):
        msg = msg[len("error: "):]
    return msg[:300]


def parse_time(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def age_seconds(value, now):
    t = parse_time(value)
    if t is None:
        return None
    return max(0, int((now - t).total_seconds()))


# ---------------------------------------------------------------------------
# Analysis (pure functions, unit tested)
# ---------------------------------------------------------------------------

def analyze_nodes(nodes_json, now):
    items = nodes_json.get("items", [])
    result = {"total": len(items), "ready": 0, "problems": []}
    for node in items:
        name = node.get("metadata", {}).get("name", "?")
        spec = node.get("spec", {})
        conditions = {c.get("type"): c for c in node.get("status", {}).get("conditions", [])}
        ready = conditions.get("Ready", {})
        reasons = []
        severity = "ok"
        if ready.get("status") == "True":
            result["ready"] += 1
        else:
            severity = "error"
            reasons.append("NotReady" if ready.get("status") == "False" else "Unknown")
        for cond in NODE_PRESSURE_CONDITIONS:
            if conditions.get(cond, {}).get("status") == "True":
                reasons.append(cond)
                severity = max(severity, "warning", key=SEVERITY_ORDER.get)
        if spec.get("unschedulable"):
            reasons.append("Cordoned")
            severity = max(severity, "warning", key=SEVERITY_ORDER.get)
        if reasons:
            result["problems"].append({
                "name": name,
                "severity": severity,
                "reasons": reasons,
                "since": age_seconds(ready.get("lastTransitionTime"), now),
            })
    result["problems"].sort(key=lambda p: (-SEVERITY_ORDER[p["severity"]], p["name"]))
    return result


def pod_problem(pod, now, pending_grace):
    """Return (severity, reason) if the pod looks broken, else None."""
    status = pod.get("status", {})
    phase = status.get("phase", "Unknown")
    age = age_seconds(pod.get("metadata", {}).get("creationTimestamp"), now) or 0

    if phase == "Succeeded":
        return None
    if phase == "Failed":
        return ("warning", status.get("reason") or "Failed")
    if phase == "Unknown":
        return ("error", "Unknown")

    all_statuses = status.get("initContainerStatuses", []) + status.get("containerStatuses", [])
    for cs in all_statuses:
        waiting = cs.get("state", {}).get("waiting")
        if waiting and waiting.get("reason") in BAD_WAITING_REASONS:
            return ("error", waiting["reason"])
    for cs in all_statuses:
        terminated = cs.get("state", {}).get("terminated")
        if terminated and terminated.get("reason") in ("Error", "OOMKilled") and cs.get("restartCount", 0) > 0:
            return ("error", terminated["reason"])

    if phase == "Pending" and age >= pending_grace:
        for cond in status.get("conditions", []):
            if cond.get("type") == "PodScheduled" and cond.get("status") == "False":
                return ("warning", cond.get("reason") or "Unschedulable")
        return ("warning", "Pending")

    if phase == "Running" and age >= pending_grace and not pod.get("metadata", {}).get("deletionTimestamp"):
        for cs in status.get("containerStatuses", []):
            if not cs.get("ready", False):
                return ("warning", "NotReady")
    return None


def analyze_pods(pods_json, now, pending_grace=300, max_problems=50):
    items = pods_json.get("items", [])
    result = {"total": len(items), "running": 0, "problemCount": 0, "problems": []}
    problems = []
    for pod in items:
        meta = pod.get("metadata", {})
        status = pod.get("status", {})
        if status.get("phase") == "Running":
            result["running"] += 1
        found = pod_problem(pod, now, pending_grace)
        if not found:
            continue
        severity, reason = found
        restarts = sum(cs.get("restartCount", 0) for cs in status.get("containerStatuses", []))
        problems.append({
            "namespace": meta.get("namespace", ""),
            "name": meta.get("name", "?"),
            "severity": severity,
            "reason": reason,
            "restarts": restarts,
            "age": age_seconds(meta.get("creationTimestamp"), now),
        })
    problems.sort(key=lambda p: (-SEVERITY_ORDER[p["severity"]], -p["restarts"], p["namespace"], p["name"]))
    result["problemCount"] = len(problems)
    result["problems"] = problems[:max_problems]
    return result


def cluster_severity(cluster, unreachable_is_error=False):
    if not cluster.get("reachable"):
        return "error" if unreachable_is_error else "offline"
    severity = "ok"
    for item in cluster.get("nodes", {}).get("problems", []) + cluster.get("pods", {}).get("problems", []):
        severity = max(severity, item["severity"], key=SEVERITY_ORDER.get)
    return severity


def contexts_from_config(config_json):
    """Return (current_context, [ {name, cluster, namespace} ])."""
    contexts = []
    for ctx in config_json.get("contexts", []) or []:
        c = ctx.get("context", {}) or {}
        contexts.append({
            "name": ctx.get("name", ""),
            "cluster": c.get("cluster", ""),
            "namespace": c.get("namespace") or "default",
        })
    return config_json.get("current-context", ""), contexts


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def check_context(ctx, opts, now):
    name = ctx["name"]
    base = ["--context", name, "--request-timeout", "%ds" % opts.timeout]
    cluster = dict(ctx)
    cluster.update({"reachable": False, "error": "", "latencyMs": None})
    run = lambda args: run_kubectl(base + args, opts.kubectl, opts.kubeconfig, opts.timeout + 5)
    try:
        started = time.monotonic()
        nodes = json.loads(run(["get", "nodes", "-o", "json"]))
        cluster["latencyMs"] = int((time.monotonic() - started) * 1000)
        cluster["reachable"] = True
        cluster["nodes"] = analyze_nodes(nodes, now)
        pods = json.loads(run(["get", "pods", "--all-namespaces", "-o", "json"]))
        cluster["pods"] = analyze_pods(pods, now, opts.pending_grace)
        if ctx.get("isCurrent"):
            ns = json.loads(run(["get", "namespaces", "-o", "json"]))
            cluster["namespaces"] = sorted(i["metadata"]["name"] for i in ns.get("items", []))
    except KubectlError as e:
        cluster["error"] = str(e)
    except (ValueError, KeyError) as e:
        cluster["error"] = "cannot parse kubectl output: %s" % e
    cluster["severity"] = cluster_severity(cluster, opts.unreachable_is_error)
    return cluster


def cmd_status(opts):
    now = datetime.now(timezone.utc)
    try:
        config = json.loads(run_kubectl(["config", "view", "-o", "json"], opts.kubectl, opts.kubeconfig, 10))
    except (KubectlError, ValueError) as e:
        return {"version": SCHEMA_VERSION, "error": str(e), "clusters": [], "currentContext": ""}

    current, contexts = contexts_from_config(config)
    wanted = [c.strip() for c in (opts.contexts or "").split(",") if c.strip()]
    if wanted:
        contexts = [c for c in contexts if c["name"] in wanted]
    for c in contexts:
        c["isCurrent"] = c["name"] == current

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(8, len(contexts)))) as pool:
        clusters = list(pool.map(lambda c: check_context(c, opts, now), contexts))

    clusters.sort(key=lambda c: (LIST_ORDER[c["severity"]], not c["isCurrent"], c["name"]))
    return {
        "version": SCHEMA_VERSION,
        "generatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "currentContext": current,
        "severity": overall_severity(clusters),
        "error": "",
        "kubectl": opts.kubectl,
        "k9s": find_tool("k9s"),
        "clusters": clusters,
    }


def overall_severity(clusters):
    """Panel badge: worst real problem; offline only when nothing is reachable."""
    states = {c["severity"] for c in clusters}
    for sev in ("error", "warning", "ok"):
        if sev in states:
            return sev
    return "offline" if states else "ok"


def cmd_simple(opts, args):
    try:
        run_kubectl(args, opts.kubectl, opts.kubeconfig, 15)
        return {"ok": True, "error": ""}
    except KubectlError as e:
        return {"ok": False, "error": str(e)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kubectl", default="kubectl", help="kubectl binary")
    p.add_argument("--kubeconfig", default="", help="kubeconfig path (default: KUBECONFIG or ~/.kube/config)")
    p.add_argument("--timeout", type=int, default=5, help="per-request timeout in seconds")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("status")
    s.add_argument("--contexts", default="", help="comma-separated list of contexts (default: all)")
    s.add_argument("--unreachable-is-error", action="store_true",
                   help="report unreachable contexts as errors instead of offline")
    s.add_argument("--pending-grace", type=int, default=300, help="seconds before a Pending pod is a problem")
    u = sub.add_parser("use-context")
    u.add_argument("context")
    n = sub.add_parser("set-namespace")
    n.add_argument("context")
    n.add_argument("namespace")
    opts = p.parse_args(argv)
    opts.kubeconfig = os.path.expanduser(opts.kubeconfig) if opts.kubeconfig else None
    extend_path()
    opts.kubectl = find_tool(opts.kubectl) or opts.kubectl

    if opts.command == "status":
        out = cmd_status(opts)
    elif opts.command == "use-context":
        out = cmd_simple(opts, ["config", "use-context", opts.context])
    else:
        out = cmd_simple(opts, ["config", "set-context", opts.context, "--namespace", opts.namespace])
    json.dump(out, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
