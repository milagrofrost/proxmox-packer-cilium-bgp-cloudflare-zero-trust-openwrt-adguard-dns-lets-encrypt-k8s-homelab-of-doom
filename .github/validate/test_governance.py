"""The governance rules must agree with the lists the rest of the repo already enforces."""
import importlib.util
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RULES = yaml.safe_load((ROOT / "governance" / "rules.yaml").read_text(encoding="utf-8"))
LEVELS = ["act", "act_then_confirm", "ask_first", "never"]


def auto_revert_stateful():
    spec = importlib.util.spec_from_file_location("auto_revert", ROOT / ".github" / "auto-revert" / "auto_revert.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return set(mod.STATEFUL)


def manual_sync_apps():
    text = (ROOT / "argocd" / "apps" / "apps.yaml").read_text(encoding="utf-8")
    m = re.search(r"has \.path\.filename \(list ([^)]*)\)", text)
    return {x.removesuffix(".yaml") for x in re.findall(r'"([^"]+)"', m.group(1))}


class Rules(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(RULES["version"], 1)
        self.assertEqual(RULES["levels"], LEVELS)
        self.assertEqual(RULES["unanswered"], "do nothing")
        for key in ("escalate_when", "ask_card", "rules", "stateful_apps"):
            self.assertTrue(RULES[key], key)

    def test_each_rule_is_complete(self):
        ids = [r["id"] for r in RULES["rules"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate rule id")
        for r in RULES["rules"]:
            for key in ("id", "applies_to", "when", "level", "why"):
                self.assertTrue(r.get(key), f"{r.get('id')}: missing {key}")
            self.assertIn(r["level"], LEVELS, r["id"])
            self.assertIsInstance(r["when"], list, r["id"])

    def test_catch_all_is_last_and_asks(self):
        last = RULES["rules"][-1]
        self.assertEqual((last["id"], last["level"]), ("anything-else", "ask_first"))

    def test_changing_the_rules_always_asks(self):
        rule = next(r for r in RULES["rules"] if r["id"] == "change-the-rules")
        self.assertEqual(rule["level"], "ask_first")

    def test_nothing_that_deletes_or_holds_data_is_automatic(self):
        by_id = {r["id"]: r for r in RULES["rules"]}
        self.assertEqual(by_id["delete-data"]["level"], "never")
        self.assertEqual(by_id["stateful-change"]["level"], "ask_first")
        self.assertEqual(by_id["credentials"]["level"], "ask_first")


class AgreesWithTheRepo(unittest.TestCase):
    def test_stateful_list_matches_auto_revert(self):
        self.assertEqual(set(RULES["stateful_apps"]), auto_revert_stateful())

    def test_every_app_waiting_for_sync_is_stateful(self):
        self.assertTrue(manual_sync_apps() <= set(RULES["stateful_apps"]),
                        manual_sync_apps() - set(RULES["stateful_apps"]))

    def test_stateful_apps_exist(self):
        for app in RULES["stateful_apps"]:
            self.assertTrue((ROOT / "7-all-the-apps" / f"{app}.yaml").exists(), app)

    def test_enforced_by_points_at_real_files(self):
        for r in RULES["rules"]:
            for part in str(r.get("enforced_by", "")).split(","):
                path = part.strip().split(" ")[0]
                if "/" in path or path.endswith(".json"):
                    self.assertTrue((ROOT / path).exists(), f"{r['id']}: {path}")


class DecisionLog(unittest.TestCase):
    def test_ids_are_unique_and_rules_exist(self):
        text = (ROOT / "governance" / "decisions.md").read_text(encoding="utf-8")
        ids = re.findall(r"^### (D\d+):", text, re.M)
        self.assertTrue(ids)
        self.assertEqual(len(ids), len(set(ids)))
        known = {r["id"] for r in RULES["rules"]} | {"none"}
        for line in re.findall(r"^- Rule: (.+)$", text, re.M):
            for rid in (x.strip() for x in line.split(",")):
                self.assertIn(rid, known, rid)


if __name__ == "__main__":
    unittest.main()
