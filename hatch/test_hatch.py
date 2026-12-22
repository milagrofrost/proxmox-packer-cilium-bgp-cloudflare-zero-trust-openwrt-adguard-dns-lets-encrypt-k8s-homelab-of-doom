"""Run with: python -m unittest discover hatch"""
import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

import hatch
import web

DIGEST = "sha256:" + "a" * 64
FILES = [hatch.TEMPLATE, hatch.APPSET, hatch.RULES, hatch.GOVERNANCE, hatch.AUTO_REVERT,
         ".github/validate/validate.py"]


def app(**changes):
    base = {"name": "demo", "image": f"docker.io/x/demo:1.0@{DIGEST}", "port": 8080, "folders": ["/data"],
            "database": False, "purpose": 'says "hi" \\ bye', "home_only": False, "why_home": ""}
    return {**base, **changes}


class Scratch(unittest.TestCase):
    """A scratch copy of the files the script reads and writes."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for path in FILES:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(hatch.ROOT / path, self.root / path)


class Writing(Scratch):
    def documents(self, files):
        return {d["kind"]: d for d in yaml.safe_load_all(files["7-all-the-apps/demo.yaml"])}

    def plan(self, **changes):
        files = hatch.plan(self.root, app(**changes))
        self.assertEqual(hatch.check(self.root, app(**changes), files), [])
        return files

    def test_app_with_data(self):
        files = self.plan()
        docs = self.documents(files)
        self.assertEqual(docs["Deployment"]["spec"]["strategy"], {"type": "Recreate"})
        self.assertEqual(docs["Namespace"]["metadata"]["annotations"]["catalog.frostbit.in/purpose"],
                         'says "hi" \\ bye')
        self.assertIn("PersistentVolume", docs)
        self.assertIn("TunnelBinding", docs)
        self.assertIn("demo.frostbit.in", yaml.safe_load(files[hatch.RULES])["published"])
        self.assertNotIn(hatch.APPSET, files)

    def test_app_without_data(self):
        docs = self.documents(self.plan(folders=[]))
        self.assertNotIn("PersistentVolume", docs)
        self.assertNotIn("PersistentVolumeClaim", docs)
        self.assertNotIn("strategy", docs["Deployment"]["spec"])
        self.assertNotIn("volumes", docs["Deployment"]["spec"]["template"]["spec"])

    def test_several_folders_get_their_own_directories(self):
        docs = self.documents(self.plan(folders=["/app/data", "/app/media"]))
        mounts = docs["Deployment"]["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]
        self.assertEqual([m["subPath"] for m in mounts], ["app-data", "app-media"])

    def test_home_only_has_no_tunnel_and_no_public_name(self):
        files = self.plan(home_only=True, why_home="cameras")
        self.assertNotIn("TunnelBinding", self.documents(files))
        self.assertNotIn(hatch.RULES, files)
        self.assertIn("Reason: cameras", files["7-all-the-apps/demo.yaml"])

    def test_database_waits_for_sync_and_the_lists_agree(self):
        files = self.plan(database=True)
        self.assertIn('"demo.yaml")', files[hatch.APPSET])
        self.assertIn('"demo"}', files[hatch.AUTO_REVERT])
        self.assertIn("demo", yaml.safe_load(files[hatch.GOVERNANCE])["stateful_apps"])
        yaml.safe_load(files[hatch.GOVERNANCE])


class Reading(unittest.TestCase):
    def test_image_names(self):
        self.assertEqual(hatch.parse_image("redis"), ("docker.io", "library/redis", None))
        self.assertEqual(hatch.parse_image("ghcr.io/o/r:v1"), ("ghcr.io", "o/r", "v1"))
        with self.assertRaises(hatch.Stop):
            hatch.parse_image("o/r; rm -rf")

    def test_old_image_format_is_refused(self):
        old = (DIGEST, {"schemaVersion": 1, "fsLayers": []})
        with mock.patch.object(hatch.Registry, "get", return_value=old), self.assertRaises(hatch.Stop):
            hatch.Registry("docker.io", "x/demo").image("latest")

    def test_floating_tags(self):
        for tag in ("latest", "stable", "2", "v2-alpine"):
            self.assertTrue(hatch.floating(tag), tag)
        for tag in ("1.38.0", "v1.2", "2026-11-03", "7.4.12-alpine"):
            self.assertFalse(hatch.floating(tag), tag)

    def test_compose_for_one_container(self):
        hints = hatch.compose_hints(
            "services:\n  a:\n    image: o/r:${TAG:-2}\n    ports: ['9000:80/tcp']\n"
            "    volumes: ['./d:/data', '/etc/localtime:/etc/localtime:ro']\n    environment: [TZ=UTC]\n")
        self.assertEqual(hints, {"image": "o/r:2", "ports": [80], "folders": ["/data"], "env": ["TZ"]})

    def test_compose_it_refuses(self):
        for text in ("services:\n  a: {image: x}\n  db: {image: y}\n",
                     "services:\n  a: {image: x, privileged: true}\n",
                     "services:\n  a: {image: x, volumes: ['/var/run/docker.sock:/var/run/docker.sock']}\n",
                     "services:\n  a: {image: x, environment: {ADMIN_PASSWORD: hunter2}}\n",
                     "services:\n  a: {build: .}\n"):
            with self.assertRaises(hatch.Stop, msg=text):
                hatch.compose_hints(text)


class Asking(Scratch):
    def run_main(self, answers, args=("x/demo:1.0",), volumes=None):
        config = {"ExposedPorts": {"8080/tcp": {}}, "Volumes": volumes}
        with mock.patch.object(hatch.Registry, "image", return_value=(DIGEST, config)), \
                mock.patch("builtins.input", side_effect=answers), mock.patch("builtins.print"):
            return hatch.main(list(args), root=self.root)

    def test_accepting_the_defaults_writes_the_app(self):
        self.assertEqual(self.run_main(["", "", "", "", "a demo", ""]), 0)
        self.assertTrue((self.root / "7-all-the-apps/demo.yaml").exists())

    def test_needing_a_database_writes_nothing(self):
        self.assertEqual(self.run_main(["yes"]), 1)
        self.assertFalse((self.root / "7-all-the-apps/demo.yaml").exists())

    def test_dry_run_writes_nothing(self):
        before = (self.root / hatch.RULES).read_bytes()
        self.assertEqual(self.run_main(["", "", "", "", "a demo", ""], ("x/demo:1.0", "--dry-run")), 0)
        self.assertFalse((self.root / "7-all-the-apps/demo.yaml").exists())
        self.assertEqual((self.root / hatch.RULES).read_bytes(), before)

    def test_reserved_name(self):
        self.assertEqual(self.run_main(["", "velero", "", "", "a demo", ""]), 1)


class Web(Scratch):
    def request(self, **changes):
        return {"source": "x/demo:1.0", "name": "demo", "port": "8080", "purpose": "a demo",
                "folders": [""], **changes}

    def preview(self, request):
        config = {"ExposedPorts": {"8080/tcp": {}}}
        with mock.patch.object(hatch.Registry, "image", return_value=(DIGEST, config)), \
                mock.patch.object(web, "REPO_DIR", str(self.root)):
            return web.preview(request)

    def test_preview_shows_the_changes_and_writes_nothing(self):
        result = self.preview(self.request())
        self.assertEqual([f["path"] for f in result["files"]], ["7-all-the-apps/demo.yaml", hatch.RULES])
        self.assertIn("+- demo.frostbit.in", result["files"][1]["diff"])
        self.assertFalse((self.root / "7-all-the-apps/demo.yaml").exists())

    def test_an_address_in_use_is_refused(self):
        rules = self.root / hatch.RULES
        rules.write_text("published:\n- router.frostbit.in\n", encoding="utf-8")
        with self.assertRaises(hatch.Stop):
            self.preview(self.request(name="router"))

    def test_more_than_one_container_is_refused(self):
        with self.assertRaises(hatch.Stop):
            self.preview(self.request(needs_more=True))

    def test_only_known_registries_are_fetched(self):
        with self.assertRaises(hatch.Stop):
            self.preview(self.request(source="10.0.0.1:5000/x:1.0"))

    def test_the_pull_request_says_when_it_publishes_a_name(self):
        app_ = app()
        self.assertIn("new name on the internet: `demo.frostbit.in`", web.description(app_))
        self.assertNotIn("on the internet", web.description(app(home_only=True, why_home="cameras")))

    def test_no_token_no_pull_request(self):
        with mock.patch.object(web, "TOKEN", ""), self.assertRaises(hatch.Stop):
            web.open_pull_request(self.request())


class Deployed(unittest.TestCase):
    def test_the_app_file_has_the_fingerprint_of_the_code(self):
        # The pod takes the code from main when it starts. Argo CD only replaces it if the app file changes.
        code = hashlib.sha256()
        for name in ("hatch.py", "web.py", "index.html", "logo.svg"):
            code.update((hatch.ROOT / "hatch" / name).read_bytes().replace(b"\r\n", b"\n"))
        expected = code.hexdigest()[:12]
        text = (hatch.ROOT / "7-all-the-apps/hatch.yaml").read_text(encoding="utf-8")
        self.assertIn(f'hatch/code: "{expected}"', text,
                      f'the code changed: set hatch/code to "{expected}" in 7-all-the-apps/hatch.yaml')


if __name__ == "__main__":
    unittest.main()
