import json
import os
import unittest
import urllib.error

import upgrade_check as u

D1 = "sha256:" + "a" * 64
D2 = "sha256:" + "b" * 64

DIFF = f"""\
diff --git a/7-all-the-apps/ollama.yaml b/7-all-the-apps/ollama.yaml
--- a/7-all-the-apps/ollama.yaml
+++ b/7-all-the-apps/ollama.yaml
@@ -10 +10 @@
-          image: docker.io/ollama/ollama:0.40.14@{D1}
+          image: docker.io/ollama/ollama:0.40.23@{D2}
diff --git a/7-all-the-apps/lan.yaml b/7-all-the-apps/lan.yaml
--- a/7-all-the-apps/lan.yaml
+++ b/7-all-the-apps/lan.yaml
@@ -5 +5 @@
-        image: docker.io/aceberg/watchyourlan@{D1}
+        image: docker.io/aceberg/watchyourlan:2.1.4@{D1}
diff --git a/7-all-the-apps/new.yaml b/7-all-the-apps/new.yaml
--- a/7-all-the-apps/new.yaml
+++ b/7-all-the-apps/new.yaml
@@ -0,0 +1 @@
+        image: docker.io/someone/brandnew:1.0.0
"""


def rel(tag, body="", **kw):
    return {"tag_name": tag, "body": body, "html_url": f"https://example/{tag}", **kw}


class Diff(unittest.TestCase):
    def test_only_real_upgrades(self):
        ch = u.parse_diff(DIFF)
        self.assertEqual([c["name"] for c in ch], ["ollama/ollama"])
        self.assertTrue(ch[0]["old"].endswith(D1) and ch[0]["new"].endswith(D2))

    def test_split_ref(self):
        self.assertEqual(u.split_ref(f"docker.io/library/nginx:1.31.8@{D1}"), ("library/nginx", "1.31.8", D1))
        self.assertEqual(u.split_ref("nginx:latest"), ("library/nginx", "latest", None))
        self.assertEqual(u.split_ref("ghcr.io/twin/gatus:v5.38.0"), ("ghcr.io/twin/gatus", "v5.38.0", None))
        self.assertEqual(u.split_ref("localhost:5000/app:1"), ("localhost:5000/app", "1", None))

    def test_templated_refs_are_ignored(self):
        d = "+++ b/x.yaml\n-  image: {{ .Values.a }}\n+  image: {{ .Values.b }}\n"
        self.assertEqual(u.parse_diff(d), [])

    def test_same_change_in_two_places_is_listed_once(self):
        d = (f"+++ b/x.yaml\n-  image: a/b:1.0@{D1}\n+  image: a/b:1.1@{D2}\n"
             f"-  image: a/b:1.0@{D1}\n+  image: a/b:1.1@{D2}\n"
             f"+++ b/y.yaml\n-  image: a/b:1.0@{D1}\n+  image: a/b:1.1@{D2}\n")
        self.assertEqual(len(u.parse_diff(d)), 1)

    def test_digest_only_change_is_kept(self):
        d = f"+++ b/x.yaml\n-  image: postgres:17@{D1}\n+  image: postgres:17@{D2}\n"
        self.assertEqual(len(u.parse_diff(d)), 1)


class Versions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(u.parse_version("v5.38.0"), (5, 38, 0))
        self.assertEqual(u.parse_version("1.43.5.11079-b3b13e506-ls331"), (1, 43, 5, 11079))
        self.assertEqual(u.parse_version("7.4.12-alpine"), (7, 4, 12))
        self.assertEqual(u.parse_version("release-1.31.11"), (1, 31, 11))
        self.assertEqual(u.parse_version("netatalk-4-6-2", hyphen=True), (4, 6, 2))
        self.assertIsNone(u.parse_version("latest"))
        self.assertIsNone(u.parse_version(None))

    def test_major(self):
        self.assertTrue(u.is_major_jump((1, 9), (2, 0)))
        self.assertFalse(u.is_major_jump((1, 9), (1, 10)))
        self.assertFalse(u.is_major_jump((2025, 11), (2026, 1), calver=True))

    def test_select_between(self):
        rs = [rel("v1.3"), rel("v1.2"), rel("v1.2-rc1", prerelease=True), rel("v1.1"), rel("v1.0"), rel("junk")]
        self.assertEqual([r["tag_name"] for r in u.select_releases(rs, (1, 0), (1, 2))], ["v1.2", "v1.1"])
        self.assertEqual(u.select_releases([rel("v1.1", draft=True)], (1, 0), (1, 2)), [])


class Notes(unittest.TestCase):
    def test_scan_lines(self):
        body = "\n".join([
            "## v2", "- BREAKING: config format changed", "- fixes CVE-2026-1234 in libx",
            "- the old flag was removed", "- nice new button", "", "Before upgrading, back up your data",
        ])
        strong, weak, sec = u.scan_notes(body)
        self.assertEqual(len(strong), 2)
        self.assertEqual(len(sec), 1)
        self.assertEqual(len(weak), 1)
        self.assertEqual(u.scan_notes(None), ([], [], []))

    def test_long_lines_are_cut(self):
        strong, _, _ = u.scan_notes("BREAKING " + "x" * 500)
        self.assertLessEqual(len(strong[0]), 203)

    def change(self, old, new):
        return {"old": old, "new": new, "file": "f.yaml", "name": u.split_ref(old)[0]}

    def test_notes_found_and_counted(self):
        src = {"ollama/ollama": {"repo": "ollama/ollama"}}
        fetch = lambda repo, tok: [rel("v0.40.23", "BREAKING: new default"), rel("v0.40.15"), rel("v0.40.14", "BREAKING old")]
        c = self.change("ollama/ollama:0.40.14", "ollama/ollama:0.40.23")
        u.notes_for(c, src, "t", fetch)
        self.assertEqual([r["tag"] for r in c["notes"]["releases"]], ["v0.40.23", "v0.40.15"])
        self.assertEqual(c["notes"]["strong"], 1)
        self.assertIn("breaking", u.verdict(c)[0])

    def test_no_source(self):
        c = self.change("x/y:1.0", "x/y:1.1")
        u.notes_for(c, {}, "", lambda *a: [])
        self.assertIn("no release-notes source", c["notes"]["problem"])
        self.assertEqual(u.verdict(c), [])

    def test_same_version_rebuild(self):
        c = self.change(f"postgres:17.11@{D1}", f"postgres:17.11@{D2}")
        u.notes_for(c, {"library/postgres": {"repo": "a/b"}}, "", lambda *a: self.fail("should not fetch"))
        self.assertIn("rebuilt", c["notes"]["problem"])

    def test_fetch_error_is_reported_not_raised(self):
        def boom(repo, tok):
            raise urllib.error.URLError("down")
        c = self.change("a/b:1.0", "a/b:1.1")
        u.notes_for(c, {"a/b": {"repo": "a/b"}}, "", boom)
        self.assertIn("could not fetch", c["notes"]["problem"])

    def test_major_jump_holds_but_calver_does_not(self):
        c = self.change("a/b:1.9.0", "a/b:2.0.0")
        u.notes_for(c, {"a/b": {"repo": "a/b"}}, "", lambda *a: [rel("v2.0.0")])
        self.assertIn("major version jump", u.verdict(c))
        c2 = self.change("a/b:2025.11.1", "a/b:2026.1.0")
        u.notes_for(c2, {"a/b": {"repo": "a/b", "calver": True}}, "", lambda *a: [rel("2026.1.0")])
        self.assertEqual(u.verdict(c2), [])


class Trivy(unittest.TestCase):
    def out(self, *vulns):
        return json.dumps({"Results": [{"Vulnerabilities": [
            {"VulnerabilityID": i, "PkgName": p, "Severity": s} for i, p, s in vulns]}]})

    def test_parse(self):
        class P:
            returncode, stdout, stderr = 0, self.out(("CVE-1", "openssl", "HIGH")), ""
        self.assertEqual(u.trivy_findings("img", lambda *a, **k: P), {("CVE-1", "openssl"): "HIGH"})

    def test_error_raises(self):
        class P:
            returncode, stdout, stderr = 1, "", "db download failed"
        with self.assertRaises(RuntimeError):
            u.trivy_findings("img", lambda *a, **k: P)

    def test_empty_results(self):
        class P:
            returncode, stdout, stderr = 0, "{}", ""
        self.assertEqual(u.trivy_findings("img", lambda *a, **k: P), {})

    def test_only_new_findings_count(self):
        old = {("CVE-1", "a"): "HIGH"}
        new = {("CVE-1", "a"): "HIGH", ("CVE-2", "b"): "CRITICAL"}
        c = {"old": "o", "new": "n"}
        u.scan_change(c, lambda ref: new if ref == "n" else old)
        self.assertEqual(c["vulns"]["new"], [{"id": "CVE-2", "package": "b", "severity": "CRITICAL"}])
        self.assertEqual(c["vulns"]["total_new_image"], 2)
        self.assertEqual(len(u.verdict(c)), 1)

    def test_clean_new_image_skips_old_scan(self):
        calls = []
        def scan(ref):
            calls.append(ref)
            return {}
        c = {"old": "o", "new": "n"}
        u.scan_change(c, scan)
        self.assertEqual(calls, ["n"])
        self.assertEqual(u.verdict(c), [])

    def test_failed_scan_holds(self):
        def scan(ref):
            raise RuntimeError("db download failed")
        c = {"old": "o", "new": "n"}
        u.scan_change(c, scan)
        self.assertIn("db download failed", c["vulns"]["problem"])
        self.assertIn("could not run", u.verdict(c)[0])


class Render(unittest.TestCase):
    def test_comment_shapes(self):
        held = {"old": "a/b:1.0", "new": "a/b:1.1", "name": "a/b",
                "notes": {"source": "a/b", "releases": [{"tag": "v1.1", "url": "https://x/v1.1",
                          "strong": ["BREAKING: x"], "weak": [], "security": ["CVE-2026-1"]}],
                          "strong": 1, "major": False, "problem": None},
                "vulns": {"new": [{"id": "CVE-9", "package": "p", "severity": "HIGH"}], "total_new_image": 1, "problem": None}}
        quiet = {"old": "c/d:2.0", "new": "c/d:2.1", "name": "c/d",
                 "notes": {"problem": "no release-notes source is listed in sources.json"},
                 "vulns": {"new": [], "total_new_image": 0, "problem": None}}
        text = u.render([held, quiet])
        self.assertTrue(text.startswith("<!-- upgrade-check -->"))
        for s in ("**Held.**", "BREAKING: x", "CVE-2026-1", "CVE-9", "upgrade-check-ok", "`c/d`", "no fixable"):
            self.assertIn(s, text)
        self.assertIn("so this passes", u.render([held], overridden=True))
        self.assertIn("No breaking-change wording", u.render([quiet]))

    def test_no_scan_data_prints_no_scan_line(self):
        c = {"old": "a/b:1.0", "new": "a/b:1.1", "name": "a/b", "notes": {"problem": "x"}}
        self.assertNotIn("Vulnerability scan", u.render([c]))
        self.assertNotIn("None", u.render([c]))

    def test_long_comment_is_cut(self):
        lines = [{"tag": f"v{i}", "url": "u", "strong": ["BREAKING " + "y" * 190] * 5, "weak": [], "security": []}
                 for i in range(8)]
        c = {"old": "a/b:1.0", "new": "a/b:9.0", "name": "a/b", "notes": {"source": "a/b", "releases": lines,
             "strong": 40, "major": True, "problem": None}}
        text = u.render([c] * 60)
        self.assertLessEqual(len(text), u.MAX_COMMENT + 200)
        self.assertIn("Cut short", text)

    def test_sources_file_is_valid(self):
        path = os.path.join(os.path.dirname(os.path.abspath(u.__file__)), "sources.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k.startswith("_"):
                continue
            self.assertEqual(k, k.lower(), k)
            self.assertIn("/", v["repo"], k)


if __name__ == "__main__":
    unittest.main()
