# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "contents", "code"))
import k8s_status as ks  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
OLD = "2026-12-01T10:00:00Z"   # 2 h before NOW
FRESH = "2026-12-01T11:59:30Z"  # 30 s before NOW


def node(name, ready="True", unschedulable=False, **pressure):
    conds = [{"type": "Ready", "status": ready, "lastTransitionTime": OLD}]
    conds += [{"type": k, "status": v} for k, v in pressure.items()]
    return {"metadata": {"name": name}, "spec": {"unschedulable": unschedulable}, "status": {"conditions": conds}}


def pod(name, phase="Running", ns="default", created=OLD, containers=None, init=None, conditions=None):
    status = {"phase": phase, "containerStatuses": containers or [], "conditions": conditions or []}
    if init:
        status["initContainerStatuses"] = init
    return {"metadata": {"name": name, "namespace": ns, "creationTimestamp": created}, "status": status}


def cs(ready=True, restarts=0, waiting=None, terminated=None):
    state = {"running": {}}
    if waiting:
        state = {"waiting": {"reason": waiting}}
    if terminated:
        state = {"terminated": {"reason": terminated}}
    return {"ready": ready, "restartCount": restarts, "state": state}


class NodeTests(unittest.TestCase):
    def test_all_ready(self):
        r = ks.analyze_nodes({"items": [node("a"), node("b")]}, NOW)
        self.assertEqual((r["total"], r["ready"], r["problems"]), (2, 2, []))

    def test_not_ready_is_error_and_sorted_first(self):
        r = ks.analyze_nodes({"items": [node("a", unschedulable=True), node("b", ready="False")]}, NOW)
        self.assertEqual(r["ready"], 1)
        self.assertEqual([p["name"] for p in r["problems"]], ["b", "a"])
        self.assertEqual(r["problems"][0]["severity"], "error")
        self.assertEqual(r["problems"][0]["reasons"], ["NotReady"])
        self.assertEqual(r["problems"][1]["reasons"], ["Cordoned"])
        self.assertEqual(r["problems"][0]["since"], 7200)

    def test_pressure_is_warning(self):
        r = ks.analyze_nodes({"items": [node("a", DiskPressure="True", MemoryPressure="False")]}, NOW)
        self.assertEqual(r["problems"][0]["severity"], "warning")
        self.assertEqual(r["problems"][0]["reasons"], ["DiskPressure"])

    def test_unknown_ready(self):
        r = ks.analyze_nodes({"items": [node("a", ready="Unknown")]}, NOW)
        self.assertEqual(r["problems"][0]["reasons"], ["Unknown"])


class PodTests(unittest.TestCase):
    def problems(self, *pods):
        return ks.analyze_pods({"items": list(pods)}, NOW, pending_grace=300)

    def test_healthy(self):
        r = self.problems(pod("a", containers=[cs()]), pod("job", phase="Succeeded"))
        self.assertEqual((r["total"], r["running"], r["problemCount"]), (2, 1, 0))

    def test_crashloop(self):
        r = self.problems(pod("a", containers=[cs(ready=False, restarts=7, waiting="CrashLoopBackOff")]))
        p = r["problems"][0]
        self.assertEqual((p["severity"], p["reason"], p["restarts"]), ("error", "CrashLoopBackOff", 7))

    def test_image_pull_in_init_container(self):
        r = self.problems(pod("a", phase="Pending", init=[cs(ready=False, waiting="ImagePullBackOff")]))
        self.assertEqual(r["problems"][0]["reason"], "ImagePullBackOff")

    def test_container_creating_is_not_a_problem(self):
        r = self.problems(pod("a", phase="Pending", created=FRESH, containers=[cs(ready=False, waiting="ContainerCreating")]))
        self.assertEqual(r["problemCount"], 0)

    def test_pending_grace(self):
        unsched = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable"}]
        fresh = pod("fresh", phase="Pending", created=FRESH, conditions=unsched)
        old = pod("old", phase="Pending", conditions=unsched)
        r = self.problems(fresh, old)
        self.assertEqual([(p["name"], p["reason"]) for p in r["problems"]], [("old", "Unschedulable")])

    def test_running_not_ready(self):
        r = self.problems(pod("a", containers=[cs(ready=False)]), pod("b", created=FRESH, containers=[cs(ready=False)]))
        self.assertEqual([p["name"] for p in r["problems"]], ["a"])
        self.assertEqual(r["problems"][0]["severity"], "warning")

    def test_failed_and_unknown(self):
        r = self.problems(pod("f", phase="Failed"), pod("u", phase="Unknown"))
        self.assertEqual([(p["name"], p["severity"]) for p in r["problems"]], [("u", "error"), ("f", "warning")])

    def test_oomkilled(self):
        r = self.problems(pod("a", containers=[cs(ready=False, restarts=2, terminated="OOMKilled")]))
        self.assertEqual(r["problems"][0]["reason"], "OOMKilled")

    def test_limit(self):
        pods = [pod("p%d" % i, phase="Failed") for i in range(10)]
        r = ks.analyze_pods({"items": pods}, NOW, max_problems=3)
        self.assertEqual((r["problemCount"], len(r["problems"])), (10, 3))


class SeverityTests(unittest.TestCase):
    def test_unreachable(self):
        self.assertEqual(ks.cluster_severity({"reachable": False}), "offline")
        self.assertEqual(ks.cluster_severity({"reachable": False}, unreachable_is_error=True), "error")

    def test_worst_item_wins(self):
        c = {"reachable": True,
             "nodes": {"problems": [{"severity": "warning"}]},
             "pods": {"problems": [{"severity": "error"}]}}
        self.assertEqual(ks.cluster_severity(c), "error")
        self.assertEqual(ks.cluster_severity({"reachable": True, "nodes": {}, "pods": {}}), "ok")


class OverallTests(unittest.TestCase):
    def test_offline_does_not_hide_health(self):
        sev = lambda *xs: ks.overall_severity([{"severity": x} for x in xs])
        self.assertEqual(sev("offline", "ok"), "ok")
        self.assertEqual(sev("offline", "ok", "warning"), "warning")
        self.assertEqual(sev("error", "warning"), "error")
        self.assertEqual(sev("offline"), "offline")
        self.assertEqual(sev(), "ok")


class ConfigTests(unittest.TestCase):
    def test_contexts(self):
        cfg = {"current-context": "b", "contexts": [
            {"name": "a", "context": {"cluster": "ca"}},
            {"name": "b", "context": {"cluster": "cb", "namespace": "demo"}}]}
        cur, ctxs = ks.contexts_from_config(cfg)
        self.assertEqual(cur, "b")
        self.assertEqual(ctxs[0]["namespace"], "default")
        self.assertEqual(ctxs[1]["namespace"], "demo")

    def test_empty_config(self):
        self.assertEqual(ks.contexts_from_config({"contexts": None}), ("", []))

    def test_short_error(self):
        err = "E1201 12:00 memcache.go:265] noise\nerror: You must be logged in to the server (Unauthorized)\n"
        self.assertEqual(ks.short_error(err), "You must be logged in to the server (Unauthorized)")


FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def read_fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class CertTests(unittest.TestCase):
    def test_utctime(self):
        der = ks.pem_to_der(read_fixture("cert-rsa.pem"))
        self.assertEqual(ks.cert_not_after(der), datetime(2030, 1, 15, 10, 30, 0, tzinfo=timezone.utc))

    def test_generalized_time(self):
        der = ks.pem_to_der(read_fixture("cert-generalized.pem"))
        self.assertEqual(ks.cert_not_after(der), datetime(2054, 4, 18, 19, 58, 56, tzinfo=timezone.utc))

    def test_client_cert_data_and_path(self):
        pem = read_fixture("cert-rsa.pem")
        import base64
        der = ks.client_cert_der({"client-certificate-data": base64.b64encode(pem).decode()}, "/")
        self.assertEqual(ks.cert_not_after(der).year, 2030)
        der = ks.client_cert_der({"client-certificate": "cert-rsa.pem"}, FIXTURES)
        self.assertEqual(ks.cert_not_after(der).year, 2030)
        self.assertIsNone(ks.client_cert_der({"token": "x"}, "/"))

    def test_cert_severity(self):
        exp = lambda days: NOW + timedelta(days=days, hours=1)
        self.assertEqual(ks.cert_info("client", exp(90), NOW, 30)["severity"], "ok")
        self.assertEqual(ks.cert_info("client", exp(20), NOW, 30)["severity"], "warning")
        self.assertEqual(ks.cert_info("client", exp(3), NOW, 30)["severity"], "error")
        expired = ks.cert_info("server", NOW - timedelta(days=2), NOW, 30)
        self.assertEqual((expired["severity"], expired["daysLeft"]), ("error", -2))

    def test_no_pem(self):
        with self.assertRaises(ValueError):
            ks.pem_to_der(b"garbage")


def deploy(name, replicas=2, available=2, ns="app", deadline=False, kind="Deployment"):
    status = {"availableReplicas": available, "readyReplicas": available}
    if deadline:
        status["conditions"] = [{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}]
    if kind == "DaemonSet":
        return {"kind": kind, "metadata": {"name": name, "namespace": ns}, "spec": {},
                "status": {"desiredNumberScheduled": replicas, "numberReady": available}}
    return {"kind": kind, "metadata": {"name": name, "namespace": ns}, "spec": {"replicas": replicas}, "status": status}


class WorkloadTests(unittest.TestCase):
    def test_grace_period_uses_first_seen(self):
        items = {"items": [deploy("web", 3, 1), deploy("ok", 2, 2), deploy("zero", 0, 0)]}
        problems, seen = ks.analyze_workloads(items, NOW, 300, {})
        self.assertEqual(problems, [])
        self.assertEqual(list(seen), ["Deployment/app/web"])
        later = NOW + timedelta(minutes=10)
        problems, seen2 = ks.analyze_workloads(items, later, 300, seen)
        self.assertEqual(len(problems), 1)
        p = problems[0]
        self.assertEqual((p["name"], p["severity"], p["ready"], p["desired"], p["since"]), ("web", "warning", 1, 3, 600))
        self.assertEqual(seen2, seen)

    def test_recovered_workload_is_forgotten(self):
        _, seen = ks.analyze_workloads({"items": [deploy("web", 3, 1)]}, NOW, 300, {})
        _, seen = ks.analyze_workloads({"items": [deploy("web", 3, 3)]}, NOW, 300, seen)
        self.assertEqual(seen, {})

    def test_deadline_exceeded_reported_immediately(self):
        problems, _ = ks.analyze_workloads({"items": [deploy("web", 2, 1, deadline=True)]}, NOW, 300, {})
        self.assertEqual((problems[0]["severity"], problems[0]["reason"]), ("error", "ProgressDeadlineExceeded"))

    def test_kinds(self):
        self.assertEqual(ks.workload_problem(deploy("db", 3, 0, kind="StatefulSet"))[:2], ("error", "NotReady"))
        self.assertEqual(ks.workload_problem(deploy("agent", 4, 3, kind="DaemonSet"))[:2], ("warning", "NotReady"))
        self.assertIsNone(ks.workload_problem(deploy("agent", 0, 0, kind="DaemonSet")))
        self.assertIsNone(ks.workload_problem({"kind": "ReplicaSet"}))


def event(name, reason, minutes_ago, count=1, typ="Warning", msg="boom", kind="Pod"):
    t = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"type": typ, "reason": reason, "message": msg, "count": count, "lastTimestamp": t,
            "involvedObject": {"kind": kind, "name": name, "namespace": "app"}, "metadata": {"namespace": "app"}}


class EventTests(unittest.TestCase):
    def test_grouping_window_and_order(self):
        evs = {"items": [
            event("web-1", "BackOff", 5, count=4),
            event("web-1", "BackOff", 2, count=2, msg="Back-off   restarting\n container"),
            event("db-0", "FailedMount", 30),
            event("old", "Failed", 120),
            event("web-1", "Pulled", 1, typ="Normal"),
        ]}
        r = ks.analyze_events(evs, NOW, 3600)
        self.assertEqual(r["total"], 2)
        first, second = r["items"]
        self.assertEqual((first["object"], first["reason"], first["count"], first["age"]), ("Pod/web-1", "BackOff", 6, 120))
        self.assertEqual(first["message"], "Back-off restarting container")
        self.assertEqual(second["reason"], "FailedMount")

    def test_event_time_variants(self):
        ev = {"series": {"lastObservedTime": "2026-12-01T11:59:00.123456Z"}}
        self.assertEqual(ks.event_time(ev), datetime(2026, 12, 1, 11, 59, tzinfo=timezone.utc))
        self.assertIsNone(ks.event_time({}))


def cluster(name, reachable=True, nodes=(), pods=(), severity=None, error=""):
    c = {"name": name, "reachable": reachable, "error": error,
         "nodes": {"problems": [{"name": n, "severity": "error", "reasons": ["NotReady"]} for n in nodes]},
         "pods": {"problems": [{"namespace": "app", "name": p, "severity": s, "reason": r} for p, s, r in pods]},
         "workloads": [], "certs": []}
    c["severity"] = severity or ks.cluster_severity(c)
    return c


class NotificationTests(unittest.TestCase):
    def run_seq(self, *steps, **kw):
        state, out = {}, []
        t = NOW
        for clusters in steps:
            notes, state = ks.compute_notifications(clusters, state, t, **kw)
            out.append(notes)
            t += timedelta(minutes=1)
        return out

    def test_first_run_is_baseline(self):
        (notes,) = self.run_seq([cluster("prod", nodes=["n1"])])
        self.assertEqual(notes, [])

    def test_new_problem_then_recovery(self):
        crash = ("web", "error", "CrashLoopBackOff")
        out = self.run_seq([cluster("prod")], [cluster("prod", pods=[crash])], [cluster("prod", pods=[crash])], [cluster("prod")])
        self.assertEqual(out[1][0]["kind"], "problems")
        self.assertIn("pod app/web: CrashLoopBackOff", out[1][0]["text"])
        self.assertEqual(out[2], [])                      # same problem: no repeat
        self.assertEqual(out[3][0]["kind"], "recovered")

    def test_warnings_need_opt_in(self):
        warn = ("web", "warning", "NotReady")
        out = self.run_seq([cluster("prod")], [cluster("prod", pods=[warn])])
        self.assertEqual(out[1], [])
        out = self.run_seq([cluster("prod")], [cluster("prod", pods=[warn])], notify_warnings=True)
        self.assertEqual(out[1][0]["severity"], "warning")

    def test_many_problems_one_notification(self):
        pods = [("p%d" % i, "error", "CrashLoopBackOff") for i in range(5)]
        out = self.run_seq([cluster("prod")], [cluster("prod", pods=pods)])
        self.assertEqual(len(out[1]), 1)
        self.assertEqual(out[1][0]["count"], 5)
        self.assertTrue(out[1][0]["text"].endswith("and 2 more"))

    def test_unreachable(self):
        down_err = cluster("prod", reachable=False, severity="error", error="timed out")
        out = self.run_seq([cluster("prod")], [down_err], [down_err], [cluster("prod")])
        self.assertEqual((out[1][0]["kind"], out[1][0]["text"]), ("unreachable", "timed out"))
        self.assertEqual(out[2], [])
        self.assertEqual(out[3][0]["kind"], "recovered")

    def test_offline_local_cluster_is_quiet(self):
        offline = cluster("kind", reachable=False, severity="offline")
        out = self.run_seq([cluster("kind")], [offline], [cluster("kind")])
        self.assertEqual(out, [[], [], []])

    def test_outage_does_not_look_like_recovery(self):
        crash = ("web", "error", "CrashLoopBackOff")
        down = cluster("prod", reachable=False, severity="offline")
        out = self.run_seq([cluster("prod", pods=[crash])], [down], [cluster("prod", pods=[crash])])
        self.assertEqual(out, [[], [], []])

    def test_cooldown_for_flapping_problem(self):
        crash = ("web", "error", "CrashLoopBackOff")
        out = self.run_seq([cluster("prod")], [cluster("prod", pods=[crash])], [cluster("prod")],
                           [cluster("prod", pods=[crash])], notify_recovery=False)
        self.assertEqual(len(out[1]), 1)
        self.assertEqual(out[3], [])

    def test_state_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CACHE_HOME"] = d
            try:
                path = ks.state_path("plasmoid 7/x")
                self.assertTrue(path.startswith(d) and path.endswith("state-plasmoid_7_x.json"))
                ks.save_state(path, {"a": 1})
                self.assertEqual(ks.load_state(path), {"a": 1})
                self.assertEqual(ks.load_state(path + ".missing"), {})
            finally:
                del os.environ["XDG_CACHE_HOME"]


class UsageTests(unittest.TestCase):
    def test_parse_quantity(self):
        self.assertEqual(ks.parse_quantity("250m"), 0.25)
        self.assertEqual(ks.parse_quantity("4"), 4)
        self.assertEqual(ks.parse_quantity("16Gi"), 16 * 2 ** 30)
        self.assertEqual(ks.parse_quantity("1000Ki"), 1024000)
        self.assertAlmostEqual(ks.parse_quantity("123456789n"), 0.123456789)
        self.assertEqual(ks.parse_quantity("1e3"), 1000)
        self.assertEqual(ks.parse_quantity("2M"), 2e6)
        with self.assertRaises(ValueError):
            ks.parse_quantity("12XB")

    def test_usage_and_hot_nodes(self):
        nodes = {"items": [
            {"metadata": {"name": "a"}, "status": {"allocatable": {"cpu": "2", "memory": "4Gi"}}},
            {"metadata": {"name": "b"}, "status": {"allocatable": {"cpu": "2", "memory": "4Gi"}}},
        ]}
        metrics = {"items": [
            {"metadata": {"name": "a"}, "usage": {"cpu": "1900m", "memory": "3900Mi"}},
            {"metadata": {"name": "b"}, "usage": {"cpu": "100m", "memory": "100Mi"}},
            {"metadata": {"name": "gone"}, "usage": {"cpu": "1", "memory": "1Gi"}},
        ]}
        result = {"problems": [{"name": "a", "severity": "error", "reasons": ["NotReady"], "since": 5}]}
        usage = ks.analyze_usage(nodes, metrics, result, warn_percent=90)
        self.assertEqual(usage, {"cpu": 50, "memory": 49})
        self.assertEqual(result["problems"], [
            {"name": "a", "severity": "error", "reasons": ["NotReady", "CPU 95%", "RAM 95%"], "since": 5}])
        result = {"problems": []}
        ks.analyze_usage(nodes, metrics, result, warn_percent=0)
        self.assertEqual(result["problems"], [])
        self.assertIsNone(ks.analyze_usage(nodes, {"items": []}, {"problems": []}))

    def test_resolve_kubeconfig(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("one.yaml", "two.yml", ".skip"):
                open(os.path.join(tmp, name), "w").close()
            os.mkdir(os.path.join(tmp, "sub"))
            one, two = os.path.join(tmp, "one.yaml"), os.path.join(tmp, "two.yml")
            self.assertEqual(ks.resolve_kubeconfig(tmp), [one, two])
            self.assertEqual(ks.resolve_kubeconfig(os.path.join(tmp, "*.yml") + "\n" + one + "," + one), [two, one])
            self.assertEqual(ks.resolve_kubeconfig(""), [])
            self.assertEqual(ks.resolve_kubeconfig("~/missing.yaml"), [os.path.expanduser("~/missing.yaml")])


FAKE_KUBECTL = r'''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if args[:2] == ["--kubeconfig", "KC"]:
    args = args[2:]
if args[:2] == ["config", "view"]:
    print(json.dumps({"current-context": "good", "contexts": [
        {"name": "good", "context": {"cluster": "g"}},
        {"name": "down", "context": {"cluster": "d"}}]}))
    sys.exit(0)
ctx = args[args.index("--context") + 1] if "--context" in args else ""
import os
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"args": args, "KUBECONFIG": os.environ.get("KUBECONFIG", "")}) + "\n")
if ctx == "down":
    sys.stderr.write("The connection to the server 127.0.0.1:1 was refused\n")
    sys.exit(1)
if "--raw" in args:
    print(json.dumps({"items": [{"metadata": {"name": "n1"}, "usage": {"cpu": "3800m", "memory": "2Gi"}}]}))
elif "nodes" in args:
    print(json.dumps({"items": [{"metadata": {"name": "n1"}, "spec": {},
        "status": {"conditions": [{"type": "Ready", "status": "True"}],
                   "allocatable": {"cpu": "4", "memory": "8Gi"}}}]}))
elif "pods" in args:
    print(json.dumps({"items": [{"metadata": {"name": "web", "namespace": "app", "creationTimestamp": "2020-01-01T00:00:00Z"},
        "status": {"phase": "Running", "containerStatuses": [{"ready": False, "restartCount": 3,
        "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}}]}))
elif "deployments,statefulsets,daemonsets" in args:
    print(json.dumps({"items": [{"kind": "Deployment", "metadata": {"name": "web", "namespace": "app"},
        "spec": {"replicas": 2}, "status": {"availableReplicas": 1, "conditions": [
        {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}]}}]}))
elif "events" in args:
    print(json.dumps({"items": [{"type": "Warning", "reason": "BackOff", "message": "Back-off", "count": 3,
        "lastTimestamp": __import__("datetime").datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "involvedObject": {"kind": "Pod", "name": "web", "namespace": "app"}}]}))
elif "namespaces" in args:
    print(json.dumps({"items": [{"metadata": {"name": "kube-system"}}, {"metadata": {"name": "app"}}]}))
elif args[:2] == ["config", "use-context"]:
    sys.exit(0 if args[2] == "good" else 1)
'''


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.kubectl = os.path.join(cls.tmp.name, "kubectl")
        with open(cls.kubectl, "w") as f:
            f.write(FAKE_KUBECTL)
        os.chmod(cls.kubectl, stat.S_IRWXU)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_main(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ks.main(["--kubectl", self.kubectl] + list(args)), 0)
        return json.loads(buf.getvalue())

    def test_status(self):
        d = self.run_main("status")
        self.assertEqual(d["currentContext"], "good")
        self.assertEqual(d["severity"], "error")
        good, down = d["clusters"]
        self.assertEqual((good["name"], good["severity"], good["isCurrent"]), ("good", "error", True))
        self.assertEqual(good["namespaces"], ["app", "kube-system"])
        self.assertEqual(good["pods"]["problems"][0]["reason"], "CrashLoopBackOff")
        self.assertEqual(good["workloads"][0]["reason"], "ProgressDeadlineExceeded")
        self.assertEqual(good["events"]["items"][0]["reason"], "BackOff")
        self.assertEqual(d["notifications"], [])  # no --instance: stateless
        self.assertEqual((down["name"], down["severity"], down["reachable"]), ("down", "offline", False))
        self.assertIn("refused", down["error"])

    def test_usage_from_metrics(self):
        good = self.run_main("status")["clusters"][0]
        self.assertEqual(good["usage"], {"cpu": 95, "memory": 25})
        self.assertEqual(good["nodes"]["problems"][0]["reasons"], ["CPU 95%"])
        good = self.run_main("status", "--no-metrics")["clusters"][0]
        self.assertIsNone(good["usage"])
        self.assertEqual(good["nodes"]["problems"], [])

    def calls(self, *args):
        """Run the helper and return the kubectl invocations it made."""
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "log")
            os.environ["FAKE_LOG"] = log
            try:
                out = self.run_main(*args)
            finally:
                del os.environ["FAKE_LOG"]
                os.environ.pop("KUBECONFIG", None)
            with open(log) as f:
                return out, [json.loads(line) for line in f]

    def test_current_namespace_only(self):
        out, calls = self.calls("status", "--current-namespace-only")
        good = [c for c in calls if "good" in c["args"] and "pods" in c["args"]][0]["args"]
        self.assertIn("--namespace", good)
        self.assertEqual(good[good.index("--namespace") + 1], "default")
        self.assertTrue(out["clusters"][0]["namespaceFiltered"])
        down = [c for c in calls if "down" in c["args"]][0]["args"]
        self.assertNotIn("--namespace", down)
        _, calls = self.calls("status")
        self.assertTrue(all("--namespace" not in c["args"] for c in calls))

    def test_multiple_kubeconfigs(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.yaml", "b.yaml", ".hidden"):
                open(os.path.join(tmp, name), "w").close()
            out, calls = self.calls("--kubeconfig", tmp + ":~/nonexistent-kc", "status")
        expected = os.pathsep.join([os.path.join(tmp, "a.yaml"), os.path.join(tmp, "b.yaml"),
                                    os.path.expanduser("~/nonexistent-kc")])
        self.assertEqual(out["kubeconfig"], expected)
        self.assertTrue(all(c["KUBECONFIG"] == expected and "--kubeconfig" not in c["args"] for c in calls))

    def test_context_filter(self):
        d = self.run_main("status", "--contexts", "down", "--unreachable-is-error")
        self.assertEqual([c["name"] for c in d["clusters"]], ["down"])
        self.assertEqual(d["severity"], "error")

    def test_instance_state_and_notifications(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["XDG_CACHE_HOME"] = tmp
            try:
                first = self.run_main("status", "--instance", "t1", "--unreachable-is-error")
                self.assertEqual(first["notifications"], [])
                self.assertTrue(os.path.exists(ks.state_path("t1")))
                second = self.run_main("status", "--instance", "t1", "--unreachable-is-error")
                self.assertEqual(second["notifications"], [])  # nothing changed
            finally:
                del os.environ["XDG_CACHE_HOME"]

    def test_use_context(self):
        self.assertTrue(self.run_main("use-context", "good")["ok"])
        self.assertFalse(self.run_main("use-context", "nope")["ok"])

    def test_missing_kubectl(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            ks.main(["--kubectl", "/nonexistent/kubectl", "status"])
        self.assertIn("not found", json.loads(buf.getvalue())["error"])


if __name__ == "__main__":
    unittest.main()
