"""Tests for check_config.py. No network: the Cloudflare API is faked.

Run: python3 -m unittest discover -s 4-zero-trust/access-config-check -p 'test_*.py' -v

No address is written out in full here (the repo is public): they are put together when the test runs.
"""
import contextlib
import io
import json
import os
import re
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import check_config as cc

ACCOUNT = "a" * 32
ZONE = "example.test"
TOKEN = "fake-token-for-tests"
GROUP_ID = "group-id-1"
APP_ID = "app-id-1"
MAIN_TF = Path(__file__).resolve().parents[1] / "terraform" / "main.tf"


def addr(name):
    return name + "@" + "mail.test"


EXPECTED = [addr("one"), addr("two")]


def hcl(emails):
    """allowed_emails the way Terraform reads it from TF_VAR_allowed_emails."""
    return "[" + ",".join('{email={email="%s"}}' % e for e in emails) + "]"


def email_rules(emails):
    return [{"email": {"email": e}} for e in emails]


def good_world():
    base = f"/accounts/{ACCOUNT}/access"
    return {
        base + "/groups": [
            {"id": "other", "name": "Another Group", "include": [{"everyone": {}}]},
            {"id": GROUP_ID, "name": "Default Group", "include": email_rules(EXPECTED), "exclude": [], "require": []},
        ],
        base + "/apps": [
            {"id": "other-app", "name": "Open App", "domain": "open." + ZONE, "type": "self_hosted"},
            {"id": APP_ID, "name": "Default Application", "domain": "*." + ZONE, "type": "self_hosted",
             "session_duration": "24h"},
        ],
        base + f"/apps/{APP_ID}/policies": [
            {"id": "p1", "name": "Default Policy", "decision": "allow", "include": [{"group": {"id": GROUP_ID}}],
             "exclude": [], "require": []},
        ],
    }


def fake_api(world):
    """A stand-in for make_get(token): answers from a dict of path -> list, or raises what it holds."""
    calls = []

    def get(path, params=None):
        calls.append(path)
        if path not in world:
            raise cc.CantCheck(f"{path}: HTTP 404 (not in the fake)")
        value = world[path]
        if isinstance(value, Exception):
            raise value
        params = params or {}
        if path == "/zones":
            return {"success": True, "result": value}
        size, page = params.get("per_page", 50), params.get("page", 1)
        return {
            "success": True,
            "result": value[(page - 1) * size: page * size],
            "result_info": {"total_count": len(value)},
        }

    get.calls = calls
    return get


def env(**over):
    values = {
        "TF_VAR_cloudflare_api_token": TOKEN,
        "TF_VAR_cloudflare_account_id": ACCOUNT,
        "TF_VAR_cloudflare_zone": ZONE,
        "TF_VAR_allowed_emails": hcl(EXPECTED),
    }
    values.update(over)
    return values


def check(world=None, **over):
    return cc.run(env(**over), fake_api(world if world is not None else good_world()))


class Matching(unittest.TestCase):
    def test_matching_setup_passes(self):
        status, lines = check()
        self.assertEqual(status, 0, lines)
        self.assertTrue(lines[0].startswith("OK"), lines)

    def test_addresses_are_compared_without_regard_to_case(self):
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/groups"][1]["include"] = email_rules([e.upper() for e in EXPECTED])
        self.assertEqual(check(world)[0], 0)

    def test_json_form_of_the_list_works_too(self):
        as_json = json.dumps([{"email": {"email": e}} for e in EXPECTED])
        self.assertEqual(check(TF_VAR_allowed_emails=as_json)[0], 0)

    def test_a_long_list_is_read_across_pages(self):
        many = [addr("p%03d" % i) for i in range(120)]
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/groups"] = [
            {"id": "g%d" % i, "name": "Filler %d" % i, "include": []} for i in range(75)
        ] + [{"id": GROUP_ID, "name": "Default Group", "include": email_rules(many)}]
        self.assertEqual(check(world, TF_VAR_allowed_emails=hcl(many))[0], 0)


class GroupDiffers(unittest.TestCase):
    def group(self, world):
        return world[f"/accounts/{ACCOUNT}/access/groups"][1]

    def test_an_extra_address_is_named(self):
        world = good_world()
        self.group(world)["include"] = email_rules(EXPECTED + [addr("stranger")])
        status, lines = check(world)
        self.assertEqual(status, 1)
        self.assertIn(addr("stranger"), "\n".join(lines))

    def test_a_missing_address_is_named(self):
        world = good_world()
        self.group(world)["include"] = email_rules(EXPECTED[:1])
        status, lines = check(world)
        self.assertEqual(status, 1)
        self.assertIn(EXPECTED[1], "\n".join(lines))

    def test_a_domain_rule_is_flagged(self):
        world = good_world()
        self.group(world)["include"] += [{"email_domain": {"domain": "mail.test"}}]
        status, lines = check(world)
        self.assertEqual(status, 1)
        self.assertIn("email_domain", "\n".join(lines))

    def test_an_everyone_rule_is_flagged(self):
        world = good_world()
        self.group(world)["include"] += [{"everyone": {}}]
        status, lines = check(world)
        self.assertEqual((status, "everyone" in "\n".join(lines)), (1, True))

    def test_exclude_rules_are_flagged(self):
        world = good_world()
        self.group(world)["exclude"] = email_rules([addr("someone")])
        self.assertEqual(check(world)[0], 1)

    def test_a_missing_group_is_flagged(self):
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/groups"] = []
        status, lines = check(world)
        self.assertEqual(status, 1)
        self.assertIn("Default Group", "\n".join(lines))


class ExtraPolicies(unittest.TestCase):
    """Policies added on purpose are named in ACCESS_EXTRA_POLICIES."""

    policies = f"/accounts/{ACCOUNT}/access/apps/{APP_ID}/policies"

    def world(self, *names):
        world = good_world()
        for name in names:
            world[self.policies].append({"id": "x-" + name, "name": name, "decision": "bypass", "include": []})
        return world

    def test_a_listed_extra_policy_is_accepted_and_mentioned(self):
        status, lines = check(self.world("home-bypass"), ACCESS_EXTRA_POLICIES="home-bypass")
        self.assertEqual(status, 0, lines)
        self.assertIn("home-bypass", lines[0])

    def test_an_unlisted_extra_policy_is_still_flagged_and_the_listed_one_is_not(self):
        status, lines = check(self.world("home-bypass", "Added by hand"), ACCESS_EXTRA_POLICIES="home-bypass")
        self.assertEqual(status, 1)
        text = "\n".join(lines[1:])
        self.assertIn("Added by hand", text)
        self.assertNotIn("home-bypass", text)

    def test_without_the_setting_an_extra_policy_is_flagged(self):
        self.assertEqual(check(self.world("home-bypass"))[0], 1)

    def test_names_are_matched_exactly(self):
        self.assertEqual(check(self.world("home-bypass"), ACCESS_EXTRA_POLICIES="Home-Bypass")[0], 1)

    def test_a_listed_policy_that_is_not_there_is_fine(self):
        self.assertEqual(check(ACCESS_EXTRA_POLICIES="home-bypass")[0], 0)

    def test_the_list_may_have_spaces_and_blanks(self):
        self.assertEqual(cc.parse_names(" a , ,b,, "), {"a", "b"})
        self.assertEqual(cc.parse_names(None), set())
        self.assertEqual(cc.parse_names(""), set())
        self.assertEqual(check(self.world("a", "b"), ACCESS_EXTRA_POLICIES=" a , ,b,, ")[0], 0)


class AppAndPolicyDiffer(unittest.TestCase):
    policies = f"/accounts/{ACCOUNT}/access/apps/{APP_ID}/policies"

    def policy(self, world):
        return world[self.policies][0]

    def test_a_bypass_decision_is_flagged(self):
        world = good_world()
        self.policy(world)["decision"] = "bypass"
        status, lines = check(world)
        self.assertEqual((status, "bypass" in "\n".join(lines)), (1, True))

    def test_a_policy_that_lets_everyone_in_is_flagged(self):
        world = good_world()
        self.policy(world)["include"] = [{"everyone": {}}]
        status, lines = check(world)
        self.assertEqual((status, "everyone" in "\n".join(lines)), (1, True))

    def test_a_policy_for_another_group_is_flagged(self):
        world = good_world()
        self.policy(world)["include"] = [{"group": {"id": "other"}}]
        self.assertEqual(check(world)[0], 1)

    def test_an_extra_policy_on_the_application_is_named(self):
        world = good_world()
        world[self.policies].append({"id": "p2", "name": "Added by hand", "decision": "allow", "include": []})
        status, lines = check(world)
        self.assertEqual(status, 1)
        self.assertIn("Added by hand", "\n".join(lines))

    def test_a_missing_policy_is_flagged(self):
        world = good_world()
        world[self.policies] = []
        self.assertEqual(check(world)[0], 1)

    def test_a_changed_domain_is_flagged(self):
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/apps"][1]["domain"] = "*.other.test"
        status, lines = check(world)
        self.assertEqual((status, "domain" in "\n".join(lines)), (1, True))

    def test_an_application_found_nowhere_is_flagged(self):
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/apps"] = []
        world["/zones"] = []
        self.assertEqual(check(world)[0], 1)


class ZoneLevelApplication(unittest.TestCase):
    """Terraform creates the application on the zone, so it may not show in the account's list."""

    def world(self):
        world = good_world()
        apps = world.pop(f"/accounts/{ACCOUNT}/access/apps")
        policies = world.pop(f"/accounts/{ACCOUNT}/access/apps/{APP_ID}/policies")
        world["/zones"] = [{"id": "zone-1"}]
        world["/zones/zone-1/access/apps"] = apps
        world[f"/zones/zone-1/access/apps/{APP_ID}/policies"] = policies
        return world

    def test_found_on_the_zone_when_the_account_list_is_empty(self):
        world = self.world()
        world[f"/accounts/{ACCOUNT}/access/apps"] = []
        self.assertEqual(check(world)[0], 0)

    def test_found_on_the_zone_when_the_account_list_is_refused(self):
        world = self.world()
        world[f"/accounts/{ACCOUNT}/access/apps"] = cc.CantCheck("HTTP 403")
        self.assertEqual(check(world)[0], 0)

    def test_refused_in_both_places_means_the_check_could_not_run(self):
        world = self.world()
        world[f"/accounts/{ACCOUNT}/access/apps"] = cc.CantCheck("HTTP 403")
        world["/zones"] = cc.CantCheck("HTTP 403")
        with self.assertRaises(cc.CantCheck):
            check(world)


class CantCheckCases(unittest.TestCase):
    def test_an_unreadable_group_list_is_not_a_finding(self):
        world = good_world()
        world[f"/accounts/{ACCOUNT}/access/groups"] = cc.CantCheck("HTTP 500")
        with self.assertRaises(cc.CantCheck):
            check(world)

    def test_an_empty_allowed_emails_is_not_an_all_clear(self):
        for text in ("", "[]", "nothing here"):
            with self.subTest(text=text), self.assertRaises(cc.CantCheck):
                check(TF_VAR_allowed_emails=text)

    def test_json_of_the_wrong_shape_is_refused(self):
        with self.assertRaises(cc.CantCheck):
            cc.parse_emails('[{"mail": "x"}]')

    def test_main_names_the_missing_settings_and_nothing_else(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(out):
            self.assertEqual(cc.main(), 2)
        self.assertIn("TF_VAR_cloudflare_api_token", out.getvalue())

    def test_main_never_prints_the_token(self):
        def boom(token):
            def get(path, params=None):
                raise cc.CantCheck(f"{path}: the server echoed {token}")
            return get

        out = io.StringIO()
        with mock.patch.dict(os.environ, env(), clear=True), mock.patch.object(cc, "make_get", boom), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cc.main(), 2)
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertIn("<token>", out.getvalue())

    def test_main_returns_the_status_of_the_comparison(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env(), clear=True), \
                mock.patch.object(cc, "make_get", lambda token: fake_api(good_world())), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cc.main(), 0)
        self.assertIn("OK", out.getvalue())


class Http(unittest.TestCase):
    """make_get against a faked urlopen."""

    def reply(self, body):
        return io.BytesIO(json.dumps(body).encode())

    def refusal(self, code, body):
        return urllib.error.HTTPError("https://x", code, "no", {}, io.BytesIO(json.dumps(body).encode()))

    def test_a_good_reply_is_returned_and_the_token_is_sent(self):
        seen = []

        def fake(request, timeout):
            seen.append(request.get_header("Authorization"))
            return self.reply({"success": True, "result": [1]})

        with mock.patch("urllib.request.urlopen", fake):
            body = cc.make_get(TOKEN)("/x", {"page": 1})
        self.assertEqual(body["result"], [1])
        self.assertEqual(seen, ["Bearer " + TOKEN])

    def test_a_refusal_is_not_retried_and_says_why(self):
        calls = []

        def fake(request, timeout):
            calls.append(1)
            raise self.refusal(403, {"errors": [{"code": 9109, "message": "no access"}]})

        with mock.patch("urllib.request.urlopen", fake), self.assertRaises(cc.CantCheck) as caught:
            cc.make_get(TOKEN)("/x")
        self.assertEqual(len(calls), 1)
        self.assertIn("403", str(caught.exception))
        self.assertIn("no access", str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_a_server_error_is_retried(self):
        answers = [self.refusal(502, {}), self.reply({"success": True, "result": []})]

        def fake(request, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch("urllib.request.urlopen", fake), mock.patch("time.sleep"):
            self.assertTrue(cc.make_get(TOKEN)("/x")["success"])

    def test_success_false_is_a_failure(self):
        def fake(request, timeout):
            return self.reply({"success": False, "errors": [{"code": 1, "message": "bad"}]})

        with mock.patch("urllib.request.urlopen", fake), self.assertRaises(cc.CantCheck):
            cc.make_get(TOKEN)("/x")


class MatchesTheTerraform(unittest.TestCase):
    """The names in check_config.py are copied from main.tf. Fail if either side changes alone."""

    def block(self, kind):
        found = re.search(r'resource "%s" "default" \{(.*?)\n\}' % kind, MAIN_TF.read_text(encoding="utf-8"), re.S)
        self.assertIsNotNone(found, kind)
        return found.group(1)

    def attr(self, body, name):
        found = re.search(r'^\s*%s\s*=\s*"([^"]*)"' % name, body, re.M)
        self.assertIsNotNone(found, name)
        return found.group(1)

    def test_names_and_settings_are_the_same(self):
        group = self.block("cloudflare_zero_trust_access_group")
        app = self.block("cloudflare_zero_trust_access_application")
        policy = self.block("cloudflare_zero_trust_access_policy")
        self.assertEqual(self.attr(group, "name"), cc.GROUP_NAME)
        self.assertEqual(self.attr(app, "name"), cc.APP_NAME)
        self.assertEqual(self.attr(app, "type"), cc.APP_TYPE)
        self.assertEqual(self.attr(app, "session_duration"), cc.SESSION)
        self.assertEqual(self.attr(app, "domain"), "*.${var.cloudflare_zone}")
        self.assertEqual(self.attr(policy, "name"), cc.POLICY_NAME)
        self.assertEqual(self.attr(policy, "decision"), cc.POLICY_DECISION)


if __name__ == "__main__":
    unittest.main()
