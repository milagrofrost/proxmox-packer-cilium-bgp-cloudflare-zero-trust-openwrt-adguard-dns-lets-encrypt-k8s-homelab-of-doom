"""Tests for the discovery script inside gatus.yaml. Nothing here touches a cluster or sends anything.

    python -m unittest discover 7-all-the-apps/gatus

The script is read out of the ConfigMap in gatus.yaml, so these test what actually gets deployed.
"""
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import yaml

HERE = pathlib.Path(__file__).parent
MANIFEST = HERE.parent / "gatus.yaml"
NONE = {"skip": set(), "log_only": set()}


def load_script():
    for doc in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")):
        if doc and doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "code":
            source = doc["data"]["discover.py"]
            break
    path = pathlib.Path(tempfile.mkdtemp()) / "discover.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("discover", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


d = load_script()
SAMPLE = json.loads((HERE / "catalog-sample.json").read_text())["services"]


def read_json(path):
    with open(path) as f:
        return json.load(f)


def put(path, text):
    with open(path, "w") as f:
        f.write(text)


def row(**kw):
    base = {"app": "demo", "namespace": "demo", "service": "service", "address": "10.0.0.5",
            "ports": "8080", "protocol": "HTTP", "web": True, "urls": []}
    return dict(base, **kw)


def find(endpoints, group, name):
    return next(e for e in endpoints if e["group"] == group and e["name"] == name)


class Build(unittest.TestCase):
    def test_web_page_must_connect_and_answer_below_500(self):
        e = find(d.build([row()], NONE), "demo", "HTTP 8080")
        self.assertEqual(e["url"], "http://10.0.0.5:8080")
        # Gatus reports a refused connection as status 0, which on its own is "below 500".
        self.assertEqual(e["conditions"], ["[CONNECTED] == true", "[STATUS] < 500"])
        self.assertEqual(e["interval"], "1m")
        self.assertEqual(e["alerts"], [{"type": "telegram"}])

    def test_other_ports_just_need_a_connection(self):
        e = find(d.build([row(ports="1883", protocol="MQTT", web=False)], NONE), "demo", "MQTT 1883")
        self.assertEqual(e["url"], "tcp://10.0.0.5:1883")
        self.assertEqual(e["conditions"], ["[CONNECTED] == true"])

    def test_https_ignores_certificate_errors(self):
        e = find(d.build([row(protocol="HTTPS")], NONE), "demo", "HTTPS 8080")
        self.assertTrue(e["client"]["insecure"])
        self.assertTrue(e["url"].startswith("https://"))

    def test_http_api_is_a_plain_connection_check(self):
        e = find(d.build([row(protocol="HTTP API", web=False)], NONE), "demo", "HTTP API 8080")
        self.assertTrue(e["url"].startswith("tcp://"))

    def test_several_ports_make_several_checks(self):
        names = [e["name"] for e in d.build([row(ports="80, 443")], NONE)]
        self.assertEqual(names, ["HTTP 80", "HTTP 443"])

    def test_ranges_and_udp_are_left_out(self):
        rows = [row(ports="30000-30009", protocol="FTP (passive data)", web=False),
                row(ports="53", protocol="UDP", web=False)]
        self.assertEqual(d.build(rows, NONE), [])

    def test_reached_only_through_a_route_uses_the_cluster_name(self):
        e = d.build([row(address="", urls=["https://x.example"], service="pages", namespace="gdrive", app="gdrive")], NONE)
        self.assertEqual(e[0]["url"], "http://pages.gdrive.svc.cluster.local:8080")

    def test_no_address_and_no_route_is_left_out(self):
        # A NodePort row shows the node port, which isn't the port the Service answers on.
        self.assertEqual(d.build([row(address="", urls=[])], NONE), [])

    def test_gatus_does_not_check_itself(self):
        self.assertEqual(d.build([row(namespace="gatus", app="gatus")], NONE), [])

    def test_clashing_names_stay_unique(self):
        rows = [row(service="a"), row(service="b")]
        names = [e["name"] for e in d.build(rows, NONE)]
        self.assertEqual(sorted(names), ["HTTP 8080", "HTTP 8080 (b)"])

    def test_same_input_gives_same_output(self):
        self.assertEqual(d.render(d.build(SAMPLE, NONE)), d.render(d.build(list(reversed(SAMPLE)), NONE)))

    def test_output_is_valid_yaml_that_gatus_can_read(self):
        data = yaml.safe_load(d.render(d.build(SAMPLE, NONE)))
        keys = [d.key_of(e["group"], e["name"]) for e in data["endpoints"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(e["url"] and e["conditions"] for e in data["endpoints"]))

    def test_real_sample(self):
        endpoints = d.build(SAMPLE, NONE)
        self.assertTrue(find(endpoints, "homeass", "HTTP 8123")["url"].endswith(":8123"))
        self.assertEqual([e["name"] for e in endpoints if e["group"] == "ftp"], ["FTP 21"])  # not the passive range


class Overrides(unittest.TestCase):
    def ov(self, **kw):
        return {"skip": set(kw.get("skip", [])), "log_only": set(kw.get("log_only", []))}

    def test_skip_by_app_namespace_or_service(self):
        for name in ("demo", "demo/service"):
            self.assertEqual(d.build([row()], self.ov(skip=[name])), [])

    def test_skip_one_port(self):
        names = [e["name"] for e in d.build([row(ports="80, 443")], self.ov(skip=["demo:443"]))]
        self.assertEqual(names, ["HTTP 80"])

    def test_log_only_keeps_the_check_but_not_the_alert(self):
        e = d.build([row()], self.ov(log_only=["demo"]))[0]
        self.assertNotIn("alerts", e)

    def test_unreadable_overrides_mean_no_overrides(self):
        self.assertEqual(d.load_overrides("/nonexistent/overrides.json"), {"skip": set(), "log_only": set()})

    def test_shipped_overrides_are_valid(self):
        for doc in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")):
            if doc and doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "overrides":
                data = json.loads(doc["data"]["overrides.json"])
                self.assertEqual(set(data), {"skip", "log_only"})


class Writing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, "endpoints.yaml")

    def test_first_write_waits_for_a_second_poll_to_agree(self):
        state = {}
        d.write(self.out, d.render([]))
        self.assertIsNone(d.step(state, [row()], NONE, self.out))  # seen once
        self.assertEqual(read_json(self.out)["endpoints"], [])  # not written yet
        self.assertIn("wrote 1 checks", d.step(state, [row()], NONE, self.out))  # seen twice

    def test_one_odd_poll_changes_nothing(self):
        state = {}
        d.write(self.out, d.render(d.build([row()], NONE)))
        d.step(state, [], NONE, self.out)  # the catalog briefly shows nothing
        d.step(state, [row()], NONE, self.out)  # and is back
        self.assertEqual(len(read_json(self.out)["endpoints"]), 1)

    def test_no_change_means_no_write(self):
        state = {}
        d.write(self.out, d.render(d.build([row()], NONE)))
        before = os.stat(self.out).st_mtime_ns
        self.assertIsNone(d.step(state, [row()], NONE, self.out))
        self.assertEqual(os.stat(self.out).st_mtime_ns, before)  # Gatus would restart its checks otherwise

    def test_removing_an_app_removes_its_checks(self):
        state = {}
        d.write(self.out, d.render(d.build([row(), row(app="b", namespace="b")], NONE)))
        d.step(state, [row()], NONE, self.out)
        self.assertIn("-1", d.step(state, [row()], NONE, self.out))

    def test_a_new_app_appears_after_two_polls(self):
        state = {}
        d.write(self.out, d.render(d.build([row()], NONE)))
        rows = [row(), row(app="new", namespace="new")]
        d.step(state, rows, NONE, self.out)
        self.assertIn("+1", d.step(state, rows, NONE, self.out))

    def test_settings_are_copied_next_to_the_checks(self):
        src, dst = os.path.join(self.dir, "src.yaml"), os.path.join(self.dir, "config", "config.yaml")
        put(src, "web: {port: 8080}\n")
        self.assertEqual(d.sync_static(src, dst), "updated the settings")
        self.assertIsNone(d.sync_static(src, dst))
        put(src, "web: {port: 9090}\n")
        self.assertEqual(d.sync_static(src, dst), "updated the settings")
        with open(dst) as f:
            self.assertIn("9090", f.read())

    def test_start_up_never_leaves_gatus_without_a_file(self):
        def refuse(*a, **k):
            raise OSError("catalog not up yet")
        with mock.patch.multiple(d, fetch=refuse, OUT=self.out, STATIC_SRC="/nonexistent",
                                 STATIC_DST=os.path.join(self.dir, "c.yaml")), mock.patch.object(d.time, "sleep"):
            d.once()
            self.assertEqual(read_json(self.out), {"endpoints": []})
            # and an existing list is never wiped by a failed start
            d.write(self.out, d.render(d.build([row()], NONE)))
            d.once()
            self.assertEqual(len(read_json(self.out)["endpoints"]), 1)


class Manifest(unittest.TestCase):
    def docs(self):
        return [x for x in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")) if x]

    def test_static_config_is_alerting_and_valid_yaml(self):
        for doc in self.docs():
            if doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "config":
                cfg = yaml.safe_load(doc["data"]["config.yaml"])
                self.assertTrue(cfg["skip-invalid-config-update"])
                self.assertEqual(cfg["alerting"]["telegram"]["default-alert"]["failure-threshold"], 3)

    def test_telegram_secret_is_optional_and_never_in_the_file(self):
        text = MANIFEST.read_text(encoding="utf-8")
        self.assertIn("optional: true", text)
        self.assertNotIn("api.telegram.org/bot", text)


if __name__ == "__main__":
    unittest.main()
