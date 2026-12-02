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
import base64
import concurrent.futures
import glob
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone

SCHEMA_VERSION = 3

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


def resolve_kubeconfig(value):
    """Expand the kubeconfig setting into a list of files.

    Entries are separated like KUBECONFIG (':'), by newlines or commas; each may be a file,
    a directory (all regular, non-hidden files in it) or a glob pattern. '~' and $VARS work.
    """
    files = []
    for entry in re.split(r"[\n,%s]" % re.escape(os.pathsep), value or ""):
        entry = os.path.expandvars(os.path.expanduser(entry.strip()))
        if not entry:
            continue
        if os.path.isdir(entry):
            matches = [os.path.join(entry, f) for f in sorted(os.listdir(entry)) if not f.startswith(".")]
        elif glob.has_magic(entry):
            matches = sorted(glob.glob(entry))
        else:
            matches = [entry]  # keep missing files so kubectl reports them
        for m in matches:
            if (os.path.isfile(m) or not os.path.exists(m)) and m not in files:
                files.append(m)
    return files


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


QUANTITY_SUFFIXES = {
    "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1,
    "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15, "E": 1e18,
    "Ki": 2 ** 10, "Mi": 2 ** 20, "Gi": 2 ** 30, "Ti": 2 ** 40, "Pi": 2 ** 50, "Ei": 2 ** 60,
}


def parse_quantity(value):
    """Kubernetes resource quantity ("250m", "4", "16Gi", "123456Ki", "1e3") as a float."""
    m = re.fullmatch(r"\s*([+-]?[0-9.]+(?:[eE][+-]?[0-9]+)?)([a-zA-Z]*)\s*", str(value))
    if not m or m.group(2) not in QUANTITY_SUFFIXES:
        raise ValueError("bad quantity: %r" % value)
    return float(m.group(1)) * QUANTITY_SUFFIXES[m.group(2)]


def analyze_usage(nodes_json, metrics_json, nodes_result, warn_percent=90):
    """CPU/memory usage from metrics.k8s.io against node allocatable.

    Returns {"cpu": %, "memory": %} for the whole cluster (or None without data) and adds a
    warning to nodes_result["problems"] for every node above warn_percent (0 = never).
    """
    alloc = {}
    for node in nodes_json.get("items", []):
        a = node.get("status", {}).get("allocatable") or node.get("status", {}).get("capacity") or {}
        try:
            alloc[node["metadata"]["name"]] = (parse_quantity(a["cpu"]), parse_quantity(a["memory"]))
        except (KeyError, ValueError):
            continue
    used_cpu = used_mem = total_cpu = total_mem = 0.0
    problems = {p["name"]: p for p in nodes_result.get("problems", [])}
    for item in metrics_json.get("items", []):
        name = item.get("metadata", {}).get("name")
        if name not in alloc:
            continue
        try:
            cpu, mem = parse_quantity(item["usage"]["cpu"]), parse_quantity(item["usage"]["memory"])
        except (KeyError, ValueError):
            continue
        a_cpu, a_mem = alloc[name]
        used_cpu, used_mem, total_cpu, total_mem = used_cpu + cpu, used_mem + mem, total_cpu + a_cpu, total_mem + a_mem
        if warn_percent <= 0:
            continue
        reasons = []
        if a_cpu and cpu * 100 / a_cpu >= warn_percent:
            reasons.append("CPU %d%%" % round(cpu * 100 / a_cpu))
        if a_mem and mem * 100 / a_mem >= warn_percent:
            reasons.append("RAM %d%%" % round(mem * 100 / a_mem))
        if not reasons:
            continue
        p = problems.get(name)
        if p is None:
            p = problems[name] = {"name": name, "severity": "warning", "reasons": [], "since": None}
            nodes_result.setdefault("problems", []).append(p)
        p["reasons"] += reasons
        p["severity"] = max(p["severity"], "warning", key=SEVERITY_ORDER.get)
    nodes_result.get("problems", []).sort(key=lambda p: (-SEVERITY_ORDER[p["severity"]], p["name"]))
    if not total_cpu or not total_mem:
        return None
    return {"cpu": round(used_cpu * 100 / total_cpu), "memory": round(used_mem * 100 / total_mem)}


def cluster_severity(cluster, unreachable_is_error=False):
    if not cluster.get("reachable"):
        return "error" if unreachable_is_error else "offline"
    severity = "ok"
    items = (cluster.get("nodes", {}).get("problems", []) + cluster.get("pods", {}).get("problems", [])
             + cluster.get("workloads", []) + cluster.get("certs", []))
    for item in items:
        severity = max(severity, item["severity"], key=SEVERITY_ORDER.get)
    return severity


def contexts_from_config(config_json):
    """Return (current_context, [ {name, cluster, namespace, user} ])."""
    contexts = []
    for ctx in config_json.get("contexts", []) or []:
        c = ctx.get("context", {}) or {}
        contexts.append({
            "name": ctx.get("name", ""),
            "cluster": c.get("cluster", ""),
            "namespace": c.get("namespace") or "default",
            "user": c.get("user", ""),
        })
    return config_json.get("current-context", ""), contexts


def named(config_json, section, key):
    for item in config_json.get(section, []) or []:
        if item.get("name") == key:
            return item.get(section[:-1], {}) or {}
    return {}


# ---------------------------------------------------------------------------
# Certificates (tiny DER reader, no third-party modules)
# ---------------------------------------------------------------------------

def _der_item(data, pos):
    """Return (tag, value_start, value_end) of the DER element at pos."""
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, pos, pos + length


def _asn1_time(tag, raw):
    text = raw.decode("ascii")
    if tag == 0x17:  # UTCTime YYMMDDHHMMSSZ
        year = int(text[:2])
        text = ("20" if year < 50 else "19") + text
    return datetime.strptime(text[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)


def cert_not_after(der):
    """notAfter of an X.509 certificate in DER form."""
    _, start, _ = _der_item(der, 0)            # Certificate
    _, pos, _ = _der_item(der, start)          # tbsCertificate (enter)
    tag, _, end = _der_item(der, pos)
    if tag == 0xA0:                            # optional [0] version
        pos = end
    for _ in range(3):                         # serialNumber, signature, issuer
        _, _, pos = _der_item(der, pos)
    _, vstart, _ = _der_item(der, pos)         # validity
    _, _, after_not_before = _der_item(der, vstart)
    tag, s, e = _der_item(der, after_not_before)
    return _asn1_time(tag, der[s:e])


def pem_to_der(pem):
    """DER bytes of the first certificate in a PEM text."""
    text = pem.decode("ascii", "ignore") if isinstance(pem, bytes) else pem
    m = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", text, re.S)
    if not m:
        raise ValueError("no PEM certificate found")
    return base64.b64decode("".join(m.group(1).split()))


def cert_info(kind, not_after, now, warn_days):
    days = int((not_after - now).total_seconds() // 86400)
    if not_after <= now:
        severity = "error"
    elif days < min(7, warn_days):
        severity = "error"
    elif days < warn_days:
        severity = "warning"
    else:
        severity = "ok"
    return {"kind": kind, "expires": not_after.strftime("%Y-%m-%dT%H:%M:%SZ"), "daysLeft": days,
            "severity": severity}


def client_cert_der(user, base_dir):
    """DER of the user's client certificate from kubeconfig, or None (token/exec auth)."""
    if user.get("client-certificate-data"):
        return pem_to_der(base64.b64decode(user["client-certificate-data"]))
    path = user.get("client-certificate")
    if path:
        path = os.path.join(base_dir, os.path.expanduser(path))
        with open(path, "rb") as f:
            return pem_to_der(f.read())
    return None


def server_cert_der(server_url, server_name=None, timeout=3):
    """DER of the API server certificate; the chain is not verified, only the expiry is read."""
    u = urllib.parse.urlparse(server_url)
    if u.scheme != "https" or not u.hostname:
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((u.hostname, u.port or 443), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=server_name or u.hostname) as tls:
            return tls.getpeercert(binary_form=True)


# ---------------------------------------------------------------------------
# Workloads and events
# ---------------------------------------------------------------------------

def workload_problem(obj):
    """Return (severity, reason, ready, desired) for an unhealthy workload, else None."""
    kind = obj.get("kind")
    spec, status = obj.get("spec", {}), obj.get("status", {})
    if kind == "Deployment":
        desired = spec.get("replicas", 1)
        ready = status.get("availableReplicas", 0)
        if desired == 0 or ready >= desired:
            return None
        for cond in status.get("conditions", []):
            if cond.get("type") == "Progressing" and cond.get("reason") == "ProgressDeadlineExceeded":
                return ("error", "ProgressDeadlineExceeded", ready, desired)
        return ("error" if ready == 0 else "warning", "Unavailable", ready, desired)
    if kind == "StatefulSet":
        desired = spec.get("replicas", 1)
        ready = status.get("readyReplicas", 0)
        if desired == 0 or ready >= desired:
            return None
        return ("error" if ready == 0 else "warning", "NotReady", ready, desired)
    if kind == "DaemonSet":
        desired = status.get("desiredNumberScheduled", 0)
        ready = status.get("numberReady", 0)
        if desired == 0 or ready >= desired:
            return None
        return ("warning", "NotReady", ready, desired)
    return None


def analyze_workloads(workloads_json, now, grace, first_seen):
    """Unhealthy Deployments/StatefulSets/DaemonSets that stayed unhealthy longer than grace seconds.

    first_seen maps a workload key to the ISO time it was first seen unhealthy; the returned
    mapping only keeps workloads that are still unhealthy (rollouts in progress are ignored).
    """
    problems, seen = [], {}
    for obj in workloads_json.get("items", []):
        found = workload_problem(obj)
        if not found:
            continue
        meta = obj.get("metadata", {})
        key = "%s/%s/%s" % (obj.get("kind"), meta.get("namespace", ""), meta.get("name", ""))
        since = parse_time(first_seen.get(key)) or now
        seen[key] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        duration = int((now - since).total_seconds())
        severity, reason, ready, desired = found
        if duration < grace and reason != "ProgressDeadlineExceeded":
            continue
        problems.append({"kind": obj.get("kind"), "namespace": meta.get("namespace", ""),
                         "name": meta.get("name", "?"), "severity": severity, "reason": reason,
                         "ready": ready, "desired": desired, "since": duration})
    problems.sort(key=lambda p: (-SEVERITY_ORDER[p["severity"]], p["namespace"], p["name"]))
    return problems, seen


def event_time(ev):
    for value in ((ev.get("series") or {}).get("lastObservedTime"), ev.get("lastTimestamp"),
                  ev.get("eventTime"), ev.get("metadata", {}).get("creationTimestamp")):
        t = parse_time(value.split(".")[0].rstrip("Z") + "Z") if value else None
        if t:
            return t
    return None


def analyze_events(events_json, now, window, limit=20):
    """Warning events from the last `window` seconds, grouped by object and reason, newest first."""
    groups = {}
    for ev in events_json.get("items", []):
        if ev.get("type") != "Warning":
            continue
        t = event_time(ev)
        if t is None or (now - t).total_seconds() > window:
            continue
        obj = ev.get("involvedObject") or ev.get("regarding") or {}
        key = (obj.get("namespace") or ev.get("metadata", {}).get("namespace", ""),
               obj.get("kind", ""), obj.get("name", ""), ev.get("reason", ""))
        count = (ev.get("series") or {}).get("count") or ev.get("count") or 1
        g = groups.get(key)
        if g is None:
            groups[key] = g = {"namespace": key[0], "object": "%s/%s" % (key[1], key[2]), "reason": key[3],
                               "message": "", "count": 0, "time": t}
        g["count"] += count
        if t >= g["time"]:
            g["time"] = t
            g["message"] = " ".join((ev.get("message") or ev.get("note") or "").split())[:240]
    events = sorted(groups.values(), key=lambda g: g["time"], reverse=True)
    for g in events:
        g["age"] = max(0, int((now - g.pop("time")).total_seconds()))
    return {"total": len(events), "items": events[:limit]}


# ---------------------------------------------------------------------------
# Notifications (diff against the previous run)
# ---------------------------------------------------------------------------

def problem_index(cluster):
    """key -> (severity, label) for everything that is wrong in a reachable cluster."""
    out = {}
    for n in cluster.get("nodes", {}).get("problems", []):
        out["node/" + n["name"]] = (n["severity"], "node %s: %s" % (n["name"], ", ".join(n["reasons"])))
    for p in cluster.get("pods", {}).get("problems", []):
        out["pod/%s/%s" % (p["namespace"], p["name"])] = (
            p["severity"], "pod %s/%s: %s" % (p["namespace"], p["name"], p["reason"]))
    for w in cluster.get("workloads", []):
        out["workload/%s/%s/%s" % (w["kind"], w["namespace"], w["name"])] = (
            w["severity"], "%s %s/%s: %d/%d ready" % (w["kind"], w["namespace"], w["name"], w["ready"], w["desired"]))
    for c in cluster.get("certs", []):
        if c["severity"] != "ok":
            out["cert/" + c["kind"]] = (c["severity"], "%s certificate expires in %d days" % (c["kind"], c["daysLeft"]))
    return out


def compute_notifications(clusters, state, now, notify_warnings=False, notify_recovery=True,
                          cooldown=1800, max_lines=3):
    """Compare with the previous state; return (notifications, new_state).

    One notification per context at most. The first run only records a baseline.
    """
    min_level = SEVERITY_ORDER["warning" if notify_warnings else "error"]
    notifications, new_state = [], {}
    now_ts = int(now.timestamp())
    for c in clusters:
        name = c["name"]
        prev = state.get(name)
        entry = {"reachable": c["reachable"], "problems": {}, "notified": {}}
        if prev:
            entry["notified"] = {k: t for k, t in prev.get("notified", {}).items() if now_ts - t < cooldown}
        if not c["reachable"]:
            # Keep the last known problems so a short outage does not look like a recovery.
            entry["problems"] = prev.get("problems", {}) if prev else {}
            entry["downNotified"] = bool(prev and prev.get("downNotified"))
            new_state[name] = entry
            # "offline" (unreachable but not configured as an error) only notifies with notify_warnings,
            # so stopping a local kind/minikube cluster does not pop up anything by default.
            level = SEVERITY_ORDER["warning"] if c["severity"] == "offline" else SEVERITY_ORDER[c["severity"]]
            if prev and prev.get("reachable") and level >= min_level:
                entry["downNotified"] = True
                notifications.append({"context": name, "severity": "error" if c["severity"] == "error" else "warning",
                                      "kind": "unreachable", "title": name,
                                      "text": c.get("error") or "cluster unreachable"})
            continue
        current = problem_index(c)
        entry["problems"] = {k: v[0] for k, v in current.items()}
        new_state[name] = entry
        if not prev:
            continue
        new_items = [(k, sev, label) for k, (sev, label) in current.items()
                     if SEVERITY_ORDER[sev] >= min_level and k not in prev.get("problems", {})
                     and k not in entry["notified"]]
        if new_items:
            new_items.sort(key=lambda x: -SEVERITY_ORDER[x[1]])
            lines = [label for _, _, label in new_items[:max_lines]]
            if len(new_items) > max_lines:
                lines.append("and %d more" % (len(new_items) - max_lines))
            for k, _, _ in new_items:
                entry["notified"][k] = now_ts
            notifications.append({"context": name, "severity": new_items[0][1], "kind": "problems",
                                  "count": len(new_items), "title": name, "text": "\n".join(lines)})
        elif notify_recovery:
            had_bad = any(SEVERITY_ORDER[s] >= min_level for s in prev.get("problems", {}).values())
            has_bad = any(SEVERITY_ORDER[v[0]] >= min_level for v in current.values())
            if (had_bad and not has_bad) or (not prev.get("reachable", True) and prev.get("downNotified")):
                notifications.append({"context": name, "severity": "ok", "kind": "recovered",
                                      "title": name, "text": ""})
    return notifications, new_state


def state_path(instance):
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(instance))
    return os.path.join(base, "k8s-plasmoid", "state-%s.json" % safe)


def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def check_certs(ctx, config, opts, now, cert_cache):
    """Client certificate (from kubeconfig) and API server certificate (TLS, cached)."""
    certs = []
    files = opts.kubeconfig_files or [os.path.expanduser("~/.kube/config")]
    base_dir = os.path.dirname(files[0])
    try:
        der = client_cert_der(named(config, "users", ctx["user"]), base_dir)
        if der:
            certs.append(cert_info("client", cert_not_after(der), now, opts.cert_warn_days))
    except (OSError, ValueError, IndexError):
        pass
    cluster_cfg = named(config, "clusters", ctx["cluster"])
    server = cluster_cfg.get("server", "")
    cached = cert_cache.get(server)
    if cached and now.timestamp() - cached.get("checked", 0) < 6 * 3600:
        not_after = parse_time(cached.get("notAfter"))
    else:
        not_after = None
        try:
            der = server_cert_der(server, cluster_cfg.get("tls-server-name"), timeout=min(3, opts.timeout))
            if der:
                not_after = cert_not_after(der)
                cert_cache[server] = {"checked": int(now.timestamp()),
                                      "notAfter": not_after.strftime("%Y-%m-%dT%H:%M:%SZ")}
        except (OSError, ValueError, IndexError):
            pass
    if not_after:
        certs.append(cert_info("server", not_after, now, opts.cert_warn_days))
    return certs


def check_context(ctx, opts, now, config=None, state=None):
    name = ctx["name"]
    state = state if state is not None else {}
    base = ["--context", name, "--request-timeout", "%ds" % opts.timeout]
    cluster = {k: v for k, v in ctx.items() if k != "user"}
    cluster.update({"reachable": False, "error": "", "latencyMs": None})
    run = lambda args: json.loads(run_kubectl(base + args, opts.kubectl, opts.kubeconfig, opts.timeout + 5))
    # Namespaced lists: everything, or only the context's namespace (current context, filter on).
    scope = ["--all-namespaces"]
    if opts.current_namespace_only and ctx.get("isCurrent"):
        scope = ["--namespace", ctx["namespace"]]
        cluster["namespaceFiltered"] = True
    try:
        started = time.monotonic()
        nodes = run(["get", "nodes", "-o", "json"])
        cluster["latencyMs"] = int((time.monotonic() - started) * 1000)
        cluster["reachable"] = True
        cluster["nodes"] = analyze_nodes(nodes, now)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            f_pods = pool.submit(run, ["get", "pods"] + scope + ["-o", "json"])
            f_work = pool.submit(run, ["get", "deployments,statefulsets,daemonsets"] + scope + ["-o", "json"])
            f_events = pool.submit(run, ["get", "events"] + scope + ["--field-selector", "type=Warning",
                                         "-o", "json"]) if opts.events_window > 0 else None
            f_metrics = pool.submit(run, ["get", "--raw", "/apis/metrics.k8s.io/v1beta1/nodes"]) if opts.metrics else None
            f_ns = pool.submit(run, ["get", "namespaces", "-o", "json"]) if ctx.get("isCurrent") else None
            f_certs = pool.submit(check_certs, ctx, config or {}, opts, now, state.setdefault("certs", {}))
            cluster["pods"] = analyze_pods(f_pods.result(), now, opts.pending_grace)
            try:
                cluster["workloads"], state["workloads"] = analyze_workloads(
                    f_work.result(), now, opts.pending_grace, state.get("workloads", {}))
            except (KubectlError, ValueError):
                cluster["workloads"] = []  # e.g. no RBAC permission for apps/v1
            try:
                cluster["events"] = analyze_events(f_events.result(), now, opts.events_window) if f_events else {"total": 0, "items": []}
            except (KubectlError, ValueError):
                cluster["events"] = {"total": 0, "items": []}
            cluster["certs"] = f_certs.result()
            cluster["usage"] = None
            if f_metrics:
                try:
                    cluster["usage"] = analyze_usage(nodes, f_metrics.result(), cluster["nodes"], opts.resource_warn_percent)
                except (KubectlError, ValueError):
                    pass  # no metrics-server (or no permission): just do not show usage
            if f_ns:
                cluster["namespaces"] = sorted(i["metadata"]["name"] for i in f_ns.result().get("items", []))
    except KubectlError as e:
        cluster["error"] = str(e)
    except (ValueError, KeyError) as e:
        cluster["error"] = "cannot parse kubectl output: %s" % e
    cluster["severity"] = cluster_severity(cluster, opts.unreachable_is_error)
    return cluster


def cmd_status(opts):
    now = datetime.now(timezone.utc)
    try:
        config = json.loads(run_kubectl(["config", "view", "--raw", "-o", "json"], opts.kubectl, opts.kubeconfig, 10))
    except (KubectlError, ValueError) as e:
        return {"version": SCHEMA_VERSION, "error": str(e), "clusters": [], "currentContext": "", "notifications": []}

    current, contexts = contexts_from_config(config)
    wanted = [c.strip() for c in (opts.contexts or "").split(",") if c.strip()]
    if wanted:
        contexts = [c for c in contexts if c["name"] in wanted]
    for c in contexts:
        c["isCurrent"] = c["name"] == current

    path = state_path(opts.instance) if opts.instance else None
    state = load_state(path) if path else {}
    per_context = state.setdefault("contexts", {})
    cluster_state = {c["name"]: per_context.setdefault(c["name"], {}) for c in contexts}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(8, len(contexts)))) as pool:
        clusters = list(pool.map(lambda c: check_context(c, opts, now, config, cluster_state[c["name"]]), contexts))

    notifications, state["notify"] = compute_notifications(
        clusters, state.get("notify", {}), now, opts.notify_warnings, not opts.no_recovery)
    state["contexts"] = cluster_state  # forget contexts that were removed from kubeconfig
    if path:
        try:
            save_state(path, state)
        except OSError:
            pass

    clusters.sort(key=lambda c: (LIST_ORDER[c["severity"]], not c["isCurrent"], c["name"]))
    return {
        "version": SCHEMA_VERSION,
        "generatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "currentContext": current,
        "severity": overall_severity(clusters),
        "error": "",
        "kubectl": opts.kubectl,
        "kubeconfig": os.environ.get("KUBECONFIG", "") if opts.kubeconfig_files else "",
        "k9s": find_tool("k9s"),
        "clusters": clusters,
        "notifications": notifications if path else [],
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
    p.add_argument("--kubeconfig", default="",
                   help="kubeconfig files, ':'-separated; directories and globs allowed (default: KUBECONFIG or ~/.kube/config)")
    p.add_argument("--timeout", type=int, default=5, help="per-request timeout in seconds")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("status")
    s.add_argument("--contexts", default="", help="comma-separated list of contexts (default: all)")
    s.add_argument("--unreachable-is-error", action="store_true",
                   help="report unreachable contexts as errors instead of offline")
    s.add_argument("--instance", default="", help="widget instance id; enables state (notifications, caches)")
    s.add_argument("--notify-warnings", action="store_true", help="notify about warnings, not only errors")
    s.add_argument("--no-recovery", action="store_true", help="do not notify when problems are resolved")
    s.add_argument("--cert-warn-days", type=int, default=30, help="warn when a certificate expires sooner")
    s.add_argument("--events-window", type=int, default=3600, help="seconds of Warning events to show (0 = off)")
    s.add_argument("--pending-grace", type=int, default=300, help="seconds before a Pending pod is a problem")
    s.add_argument("--current-namespace-only", action="store_true",
                   help="for the current context, only look at pods/workloads/events in its namespace")
    s.add_argument("--no-metrics", dest="metrics", action="store_false", help="do not read node CPU/memory usage")
    s.add_argument("--resource-warn-percent", type=int, default=90,
                   help="warn when a node uses this much CPU or memory (0 = never)")
    u = sub.add_parser("use-context")
    u.add_argument("context")
    n = sub.add_parser("set-namespace")
    n.add_argument("context")
    n.add_argument("namespace")
    opts = p.parse_args(argv)
    # All kubectl calls (and their exec auth plugins) read the files through KUBECONFIG, which also merges them.
    opts.kubeconfig_files = resolve_kubeconfig(opts.kubeconfig)
    opts.kubeconfig = None
    if opts.kubeconfig_files:
        os.environ["KUBECONFIG"] = os.pathsep.join(opts.kubeconfig_files)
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
