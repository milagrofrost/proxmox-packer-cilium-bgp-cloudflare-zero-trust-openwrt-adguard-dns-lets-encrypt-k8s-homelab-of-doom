"""The rules must still catch what they are for.  python -m unittest discover .github/validate"""
import unittest

import yaml

import validate

APP = "7-all-the-apps/new.yaml"
GOOD = "docker.io/library/nginx:1.31.8@sha256:" + "a" * 64


def deployment(image=GOOD, **pod):
    return {"kind": "Deployment", "metadata": {"name": "deploy", "namespace": "new"},
            "spec": {"template": {"spec": {"containers": [{"image": image}], **pod}}}}


def rules_hit(found):
    return [finding[0] for finding in found]


class Rules(unittest.TestCase):
    def test_images(self):
        self.assertEqual(rules_hit(validate.image_findings(APP, deployment())), [])
        digest = "@sha256:" + "a" * 64
        for bad in ["nginx", "nginx:latest", "nginx:1.31.8", "nginx" + digest, "nginx:latest" + digest]:
            with self.subTest(bad):
                self.assertEqual(rules_hit(validate.image_findings(APP, deployment(bad))), ["image"])

    def test_cronjob_images_are_checked(self):
        job = {"kind": "CronJob",
               "spec": {"jobTemplate": {"spec": deployment("nginx")["spec"]}}}
        self.assertEqual(rules_hit(validate.image_findings(APP, job)), ["image"])

    def test_secrets(self):
        ok = {"kind": "Secret", "data": {"api-token": validate.PLACEHOLDER}}
        self.assertEqual(list(validate.secret_findings(APP, ok)), [])
        for bad in [{"data": {"token": "c2VjcmV0"}}, {"stringData": {"token": "hunter2"}}]:
            found = list(validate.secret_findings(APP, {"kind": "Secret", **bad}))
            self.assertEqual(rules_hit(found), ["secret"])
            self.assertNotIn("hunter2", str(found))
            self.assertNotIn("c2VjcmV0", str(found))

    def test_volume_needs_recreate(self):
        doc = deployment(volumes=[{"persistentVolumeClaim": {"claimName": "nfs"}}])
        self.assertEqual(rules_hit(validate.app_findings(APP, doc, set())), ["recreate"])
        doc["spec"]["strategy"] = {"type": "Recreate"}
        self.assertEqual(rules_hit(validate.app_findings(APP, doc, set())), [])

    def test_host_access(self):
        doc = deployment(hostNetwork=True)
        self.assertEqual(rules_hit(validate.app_findings(APP, doc, set())), ["host-access"])

    def test_database_waits_for_sync(self):
        doc = deployment(GOOD.replace("nginx", "postgres"))
        self.assertEqual(rules_hit(validate.app_findings(APP, doc, set())), ["database-sync"])
        self.assertEqual(rules_hit(validate.app_findings(APP, doc, {"new.yaml"})), [])

    def test_new_hostname_and_stale_entries(self):
        rules = {"published": ["old.example.com"], "exceptions": {"image": ["gone.yaml nginx"]}}
        problems = validate.review([], {"new.example.com": APP}, rules)
        self.assertEqual(sorted(p.split("]")[0] for p in problems), ["[published", "[stale", "[stale"])

    def test_exception_covers_only_its_own_entry(self):
        rules = {"exceptions": {"image": [f"{APP} nginx:1"]}}
        found = [("image", APP, "nginx:1", "pin"), ("image", APP, "nginx:2", "pin")]
        problems = validate.review(found, {}, rules)
        self.assertEqual(len(problems), 1)
        self.assertIn("nginx:2", problems[0])

    def test_yaml_reading(self):
        with self.assertRaises(yaml.YAMLError):
            validate.documents("a: 1\na: 2\n")
        self.assertEqual(validate.without_nulls({"rules": [{"matches": None, "a": 1}]}),
                         {"rules": [{"a": 1}]})

    def test_manual_sync_list_is_still_readable(self):
        appset = (validate.ROOT / "argocd/apps/apps.yaml").read_text(encoding="utf-8")
        self.assertIsNotNone(validate.MANUAL_LIST.search(appset))
        yaml.safe_load(appset)


if __name__ == "__main__":
    unittest.main()
