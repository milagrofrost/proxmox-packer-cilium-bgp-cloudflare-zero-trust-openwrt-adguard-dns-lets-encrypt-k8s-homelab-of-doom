import datetime
import json
import os
import subprocess
import tempfile
import unittest

import auto_revert as ar

OLD = "spec:\n  containers:\n  - image: docker.io/foo/bar:1.0.0@sha256:aaa\n    name: c\n"
NEW = "spec:\n  containers:\n  - image: docker.io/foo/bar:1.1.0@sha256:bbb\n    name: c\n"
RENOVATE = '{\n  "packageRules": [\n    {\n      "description": "x",\n      "enabled": true\n    }\n  ]\n}\n'


class Repo:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        os.makedirs(os.path.join(self.dir, ar.APPS_DIR))

    def git(self, *a):
        return subprocess.run(["git", "-C", self.dir, *a], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files, msg, days_ago=0):
        for path, text in files.items():
            full = os.path.join(self.dir, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", newline="") as f:
                f.write(text)
        self.git("add", "-A")
        when = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_ago)).isoformat()
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        subprocess.run(["git", "-C", self.dir, "commit", "-q", "-m", msg], check=True, env=env)
        return self.git("rev-parse", "HEAD")


def app_file(app):
    return "%s/%s.yaml" % (ar.APPS_DIR, app)


class Decide(unittest.TestCase):
    def setUp(self):
        self.r = Repo()
        self.r.commit({app_file("web"): OLD, "renovate.json": RENOVATE}, "add web", days_ago=3)

    def test_reverts_the_last_change(self):
        c = self.r.commit({app_file("web"): NEW}, "Update bar to 1.1.0")
        p = ar.decide(self.r.dir, "web", c)
        self.assertEqual(p["action"], "revert")
        self.assertEqual(p["commit"], c)
        self.assertEqual(p["old_content"], OLD)
        self.assertEqual(p["bad_versions"], [{"package": "docker.io/foo/bar", "tag": "1.1.0"}])

    def test_revision_may_be_a_later_commit_that_did_not_touch_the_app(self):
        c = self.r.commit({app_file("web"): NEW}, "Update bar")
        later = self.r.commit({app_file("other"): OLD}, "something else")
        self.assertEqual(ar.decide(self.r.dir, "web", later)["commit"], c)

    def test_stateful_apps_are_never_reverted(self):
        for app in sorted(ar.STATEFUL):
            self.assertEqual(ar.decide(self.r.dir, app, "abcdef1")["action"], "skip", app)

    def test_old_change_is_not_blamed(self):
        c = self.r.commit({app_file("web"): NEW}, "Update bar", days_ago=2)
        p = ar.decide(self.r.dir, "web", c)
        self.assertEqual(p["action"], "skip")
        self.assertIn("too old", p["reason"])

    def test_a_revert_is_not_reverted_again(self):
        self.r.commit({app_file("web"): NEW}, "Update bar")
        c = self.r.commit({app_file("web"): OLD}, "Revert web to its previous version")
        p = ar.decide(self.r.dir, "web", c)
        self.assertEqual(p["action"], "skip")
        self.assertIn("loop", p["reason"])

    def test_file_changed_again_since(self):
        c = self.r.commit({app_file("web"): NEW}, "Update bar")
        self.r.commit({app_file("web"): NEW + "# newer\n"}, "tweak web")
        p = ar.decide(self.r.dir, "web", c)
        self.assertEqual(p["action"], "skip")
        self.assertIn("changed again", p["reason"])

    def test_new_file_has_nothing_to_go_back_to(self):
        c = self.r.commit({app_file("fresh"): OLD}, "add fresh")
        self.assertEqual(ar.decide(self.r.dir, "fresh", c)["action"], "skip")

    def test_rejects_odd_input(self):
        for app, rev in [("../etc", "abcdef1"), ("web; rm -rf", "abcdef1"), ("web", "main"), ("web", "abc"), ("", "abcdef1")]:
            self.assertEqual(ar.decide(self.r.dir, app, rev)["action"], "skip", (app, rev))

    def test_digest_only_change_has_no_version_to_skip(self):
        same_tag = OLD.replace("sha256:aaa", "sha256:ccc")
        c = self.r.commit({app_file("web"): same_tag}, "Update bar digest")
        p = ar.decide(self.r.dir, "web", c)
        self.assertEqual(p["action"], "revert")
        self.assertEqual(p["bad_versions"], [])

    def test_two_images_only_the_changed_one_is_named(self):
        two_old = OLD + "  - image: docker.io/foo/side:2.0.0@sha256:sss\n"
        two_new = NEW + "  - image: docker.io/foo/side:2.0.0@sha256:sss\n"
        self.r.commit({app_file("pair"): two_old}, "add pair", days_ago=3)
        c = self.r.commit({app_file("pair"): two_new}, "Update bar")
        self.assertEqual(ar.decide(self.r.dir, "pair", c)["bad_versions"], [{"package": "docker.io/foo/bar", "tag": "1.1.0"}])


class Apply(unittest.TestCase):
    def test_puts_the_file_back_and_tells_renovate(self):
        r = Repo()
        r.commit({app_file("web"): OLD, "renovate.json": RENOVATE}, "add web", days_ago=3)
        c = r.commit({app_file("web"): NEW}, "Update bar")
        plan = ar.decide(r.dir, "web", c)
        added = ar.apply(r.dir, plan, today="2026-12-17")
        with open(os.path.join(r.dir, app_file("web"))) as f:
            self.assertEqual(f.read(), OLD)
        with open(os.path.join(r.dir, "renovate.json")) as f:
            cfg = json.load(f)
        rule = cfg["packageRules"][-1]
        self.assertEqual(rule["matchPackageNames"], ["docker.io/foo/bar"])
        self.assertEqual(rule["allowedVersions"], "!/^1\\.1\\.0$/")
        self.assertEqual(len(added), 1)
        # twice does not add a second rule
        self.assertEqual(ar.apply(r.dir, plan, today="2026-12-17"), [])
        with open(os.path.join(r.dir, "renovate.json")) as f:
            self.assertEqual(len(json.load(f)["packageRules"]), 2)


class Images(unittest.TestCase):
    def test_split(self):
        self.assertEqual(ar.split_image("docker.io/a/b:1.2@sha256:x"), ("docker.io/a/b", "1.2"))
        self.assertEqual(ar.split_image("eclipse-mosquitto:1.6.14"), ("eclipse-mosquitto", "1.6.14"))
        self.assertEqual(ar.split_image("docker.io/a/b@sha256:x"), ("docker.io/a/b", None))
        self.assertEqual(ar.split_image("localhost:5000/a/b:3"), ("localhost:5000/a/b", "3"))


if __name__ == "__main__":
    unittest.main()
