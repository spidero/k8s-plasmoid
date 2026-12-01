# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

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
if ctx == "down":
    sys.stderr.write("The connection to the server 127.0.0.1:1 was refused\n")
    sys.exit(1)
if "nodes" in args:
    print(json.dumps({"items": [{"metadata": {"name": "n1"}, "spec": {},
        "status": {"conditions": [{"type": "Ready", "status": "True"}]}}]}))
elif "pods" in args:
    print(json.dumps({"items": [{"metadata": {"name": "web", "namespace": "app", "creationTimestamp": "2020-01-01T00:00:00Z"},
        "status": {"phase": "Running", "containerStatuses": [{"ready": False, "restartCount": 3,
        "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}}]}))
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
        self.assertEqual((down["name"], down["severity"], down["reachable"]), ("down", "offline", False))
        self.assertIn("refused", down["error"])

    def test_context_filter(self):
        d = self.run_main("status", "--contexts", "down", "--unreachable-is-error")
        self.assertEqual([c["name"] for c in d["clusters"]], ["down"])
        self.assertEqual(d["severity"], "error")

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
