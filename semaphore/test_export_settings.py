"""Tests for export-settings.py. From the repo root:  python3 -m unittest discover -s semaphore"""
import importlib.util
import json
import pathlib
import subprocess
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "export-settings.py"

spec = importlib.util.spec_from_file_location("export_settings", SCRIPT)
export_settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export_settings)

# A made-up export: the shape Semaphore writes, with private things in it on purpose.
EXPORT = {
    "meta": {"name": "demo", "max_parallel_tasks": 2, "alert": True, "type": ""},
    "keys": [{"name": "deploy-key", "type": "ssh", "owner": "someone", "synchronized": True}],
    "repositories": [{
        "name": "repo", "git_branch": "main", "ssh_key": "none", "monorepo": False,
        "git_url": "https://github.com/example/some-very-long-public-repository-name-for-testing-purposes",
    }],
    "inventories": [{
        "name": "host", "type": "static", "ssh_key": "deploy-key",
        "inventory": "[h]\n192.0.2.10 ansible_user=bob ansible_ssh_pass=hunter2\n",
    }],
    "environments": [{
        "name": "vars", "json": "{}",
        "env": json.dumps({
            "TF_CLI_ARGS_plan": "-detailed-exitcode",
            "TF_VAR_api_secret": "abcd1234abcd1234abcd1234abcd1234abcd",
            "PM_HOST": "192.0.2.10",
        }),
    }],
    "templates": [{
        "name": "T", "app": "ansible", "playbook": "a/b.yml", "repository": "repo", "inventory": "host",
        "environments": ["vars"], "arguments": json.dumps(["--check", "--extra-vars=password=hunter2"]),
        "allow_override_args_in_task": False, "suppress_success_alerts": True,
    }],
    "schedules": [{
        "name": "S", "template": "T", "cron_format": "0 8 * * *", "active": True,
        "task_params": {"params": {"dry_run": True, "diff": True, "note": "not a switch"}},
    }],
}


def run_script(export):
    """Run the real script the way the docs do: export in on stdin, record out on stdout."""
    return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(export),
                          capture_output=True, text=True, check=False)


def with_change(change):
    export = json.loads(json.dumps(EXPORT))
    change(export)
    return export


class CleansAnExport(unittest.TestCase):
    def setUp(self):
        result = run_script(EXPORT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.text = result.stdout
        self.record = json.loads(result.stdout)

    def test_nothing_private_survives(self):
        for private in ("192.0.2.10", "bob", "hunter2", "abcd1234abcd1234abcd1234abcd1234abcd", "someone"):
            self.assertNotIn(private, self.text)

    def test_inventories_keep_their_shape(self):
        self.assertEqual(self.record["inventories"][0]["contents"],
                         "[h]\n<ip> ansible_user=<user> ansible_ssh_pass=<hidden>\n")

    def test_only_plain_settings_show_their_value(self):
        variables = self.record["variable_groups"][0]["variables"]
        self.assertEqual(variables["TF_CLI_ARGS_plan"], "-detailed-exitcode")
        self.assertEqual(variables["TF_VAR_api_secret"], export_settings.HIDDEN)
        self.assertEqual(variables["PM_HOST"], export_settings.HIDDEN)

    def test_arguments_and_schedules_come_through(self):
        self.assertEqual(self.record["templates"][0]["arguments"], ["--check", "--extra-vars=password=<hidden>"])
        self.assertEqual(self.record["schedules"][0]["run_options"], {"diff": True, "dry_run": True})


class RefusesToWriteASecret(unittest.TestCase):
    def assert_refused(self, export):
        result = run_script(export)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "", "something was written")

    def test_an_email_address(self):
        # Built from pieces, so this file doesn't hold anything that looks like an email address.
        address = "bob" + chr(64) + "example.com"
        self.assert_refused(with_change(lambda e: e["templates"][0].update(playbook="mail " + address)))

    def test_a_long_token(self):
        token = "abcdefghijklmnopqrstuvwxyz0123456789ABCD"
        self.assert_refused(with_change(lambda e: e["environments"][0].update(
            env=json.dumps({"TF_CLI_ARGS_init": "-backend-config=key=" + token}))))

    def test_an_ip_address_in_a_name(self):
        self.assert_refused(with_change(lambda e: e["templates"][0].update(name="Deploy to 192.0.2.99")))

    def test_input_that_is_not_an_export(self):
        for text in ("not json", '{"hello": "world"}'):
            result = subprocess.run([sys.executable, str(SCRIPT)], input=text,
                                    capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")


class CommittedRecord(unittest.TestCase):
    """settings.json is public, so check the file itself, in case someone edits it by hand."""

    def setUp(self):
        self.record = json.loads((HERE / "settings.json").read_text(encoding="utf8"))

    def test_has_nothing_that_looks_like_a_secret(self):
        try:
            export_settings.refuse_if_leaky(self.record)
        except SystemExit as stop:
            self.fail(str(stop))

    def test_has_the_expected_sections(self):
        self.assertEqual(list(self.record),
                         ["_about", "project", "keys", "repositories", "inventories",
                          "variable_groups", "templates", "schedules"])


if __name__ == "__main__":
    unittest.main()
