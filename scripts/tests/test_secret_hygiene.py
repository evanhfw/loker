from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET_SCAN = ROOT / "scripts" / "secret_scan.py"
HOST_ENV_CHECK = ROOT / "scripts" / "check_host_env.py"
GITHUB_SECURITY = ROOT / "scripts" / "github_security.sh"


def run(args: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args] if args[0].endswith(".py") else args,
        cwd=kwargs.pop("cwd", ROOT),
        text=True,
        capture_output=True,
        **kwargs,
    )


class SecretScannerTests(unittest.TestCase):
    def test_detects_fake_loker_env_secret_without_printing_value(self):
        fake = "fake" + "tia" + "secretvalue123456"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yml"
            path.write_text("TIA_ALGOLIA_API_KEY=" + fake + "\n", encoding="utf-8")
            result = run([str(SECRET_SCAN), str(path)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("sensitive-env-assignment", result.stdout)
            self.assertNotIn(fake, result.stdout + result.stderr)

    def test_detects_fake_provider_tokens_and_urls_without_printing_values(self):
        values = [
            "ghp_" + "A" * 36,
            "123456789:" + "AA" + "b" * 30,
            "rtsp://camuser:" + "campass123" + "@10.0.0.2/stream",
            "postgres://api_user:" + "dbpassword123" + "@pg-shared:5432/loker",
            "AKIA" + "B" * 16,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leak.txt"
            path.write_text("\n".join(values) + "\n", encoding="utf-8")
            result = run([str(SECRET_SCAN), str(path)])
            self.assertNotEqual(result.returncode, 0)
            for value in values:
                self.assertNotIn(value, result.stdout + result.stderr)
            for rule in (
                "github-token",
                "telegram-bot-token",
                "rtsp-url-password",
                "postgres-url-password",
                "aws-access-key",
            ):
                self.assertIn(rule, result.stdout)

    def test_allows_placeholders_and_clean_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yml"
            path.write_text(
                "TIA_ALGOLIA_APP_ID=<tech-in-asia-app-id>\n"
                "TIA_ALGOLIA_API_KEY=<tech-in-asia-api-key>\n"
                "DATABASE_URL=postgres://<api_user>:<password>@pg-shared:5432/loker\n"
                "password: \"{{ env_var('LOKER_PG_PASSWORD') }}\"\n"
                "MAGIC_LINK_SECRET: \"${MAGIC_LINK_SECRET:?set}\"\n",
                encoding="utf-8",
            )
            result = run([str(SECRET_SCAN), str(path)])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_staged_scan_blocks_fake_secret_and_forbidden_env_file(self):
        fake = "fake" + "staged" + "value123456"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "config.yml").write_text(
                "TIA_ALGOLIA_API_KEY: " + fake + "\n", encoding="utf-8"
            )
            subprocess.run(["git", "add", "config.yml"], cwd=repo, check=True)
            result = run([str(SECRET_SCAN), "--staged"], cwd=repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(fake, result.stdout + result.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / ".env").write_text("TIA_ALGOLIA_API_KEY=<placeholder>\n", encoding="utf-8")
            subprocess.run(["git", "add", ".env"], cwd=repo, check=True)
            result = run([str(SECRET_SCAN), "--staged"], cwd=repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("forbidden-secret-file", result.stdout)

    def test_tracked_repo_is_clean(self):
        result = run([str(SECRET_SCAN), "--tracked"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class SecretConfigAndDocsTests(unittest.TestCase):
    def test_gitleaks_config_rules_catch_fake_values(self):
        cfg = tomllib.loads((ROOT / ".gitleaks.toml").read_text(encoding="utf-8"))
        self.assertTrue(cfg.get("extend", {}).get("useDefault"))
        rules = {r["id"]: r for r in cfg["rules"]}
        self.assertIn("loker-sensitive-env-assignment", rules)
        self.assertIn("loker-lowercase-secret-config", rules)
        self.assertIn("loker-postgres-url-password", rules)
        self.assertIn("loker-rtsp-url-password", rules)
        fake = "fake" + "gitleaks" + "value123456"
        env_rule = rules["loker-sensitive-env-assignment"]
        match = re.search(env_rule["regex"], "TIA_ALGOLIA_API_KEY=" + fake)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(env_rule["secretGroup"]), fake)
        lower_rule = rules["loker-lowercase-secret-config"]
        match = re.search(lower_rule["regex"], "password: " + fake)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(lower_rule["secretGroup"]), fake)
        url_rule = rules["loker-postgres-url-password"]
        match = re.search(
            url_rule["regex"], "postgres://api:" + fake + "@pg-shared:5432/loker"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.group(url_rule["secretGroup"]), fake)

    def test_pre_commit_and_workflow_are_wired(self):
        pre_commit = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
        self.assertIn("gitleaks", pre_commit)
        self.assertIn("scripts/pre-commit", pre_commit)
        hook = (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
        self.assertIn("scripts/pre-commit", hook)
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("gitleaks git", ci)
        self.assertIn(".gitleaks.toml", ci)
        self.assertIn("scripts/secret_scan.py", ci)

    def test_inventory_and_runbook_cover_required_names_and_actions(self):
        inventory = (ROOT / "docs" / "env-inventory.md").read_text(encoding="utf-8")
        runbook = (ROOT / "docs" / "runbooks" / "secrets.md").read_text(encoding="utf-8")
        combined = inventory + "\n" + runbook
        for name in (
            "WAHA_API_KEY",
            "RTSP_PASSWORD",
            "TELEGRAM_BOT_TOKEN",
            "LLM_API_KEY",
            "R2_SECRET_ACCESS_KEY",
            "GOOGLE_CLIENT_SECRET",
            "EMAIL_PROVIDER_API_KEY",
            "OVMS_ENDPOINT",
            "TIA_ALGOLIA_APP_ID",
            "TIA_ALGOLIA_API_KEY",
            "loker_api",
            "loker_ai",
            "loker_embed_sync",
            "loker_app_owner",
            "GITHUB_TOKEN",
        ):
            self.assertIn(name, combined)
        for term in (
            "git filter-repo",
            "homelab-docker",
            "57f5964",
            "loker-pipeline",
            "push protection",
            "Dependabot",
            "search-only",
            "admin",
            "Actions logs",
            "emergency",
        ):
            self.assertIn(term, combined)

    def test_systemd_units_load_host_env_file(self):
        for unit in ("loker-nightly.service", "loker-enrich.service", "loker-embed.service"):
            text = (ROOT / "elt" / "systemd" / unit).read_text(encoding="utf-8")
            self.assertIn("EnvironmentFile=%h/.config/loker-pipeline/env", text)

    def test_env_example_uses_tia_placeholders(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("TIA_ALGOLIA_APP_ID=<", text)
        self.assertIn("TIA_ALGOLIA_API_KEY=<", text)
        self.assertIn("public search-only", text.lower())
        self.assertIn("admin", text.lower())


class HostEnvCheckTests(unittest.TestCase):
    def test_valid_env_file_passes_without_printing_values(self):
        fake = "fake" + "host" + "secretvalue123456"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.write_text("TIA_ALGOLIA_API_KEY=" + fake + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
            result = run(
                [str(HOST_ENV_CHECK), "--file", str(path), "--require", "TIA_ALGOLIA_API_KEY"]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(fake, result.stdout + result.stderr)
            self.assertIn("mode=600", result.stdout)

    def test_bad_mode_placeholder_and_missing_required_name_fail(self):
        fake = "fake" + "host" + "secretvalue123456"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.write_text("TIA_ALGOLIA_API_KEY=" + fake + "\n", encoding="utf-8")
            os.chmod(path, 0o644)
            result = run(
                [str(HOST_ENV_CHECK), "--file", str(path), "--require", "TIA_ALGOLIA_API_KEY"]
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mode 644", result.stderr)
            self.assertNotIn(fake, result.stdout + result.stderr)

            path.write_text("TIA_ALGOLIA_API_KEY=<placeholder>\n", encoding="utf-8")
            os.chmod(path, 0o600)
            result = run(
                [str(HOST_ENV_CHECK), "--file", str(path), "--require", "TIA_ALGOLIA_API_KEY"]
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("TIA_ALGOLIA_API_KEY", result.stderr)

            result = run([str(HOST_ENV_CHECK), "--file", str(path), "--require", "MISSING_VAR"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("MISSING_VAR", result.stderr)


class GithubSecurityScriptTests(unittest.TestCase):
    def test_dry_run_lists_enablement_commands_without_gh(self):
        result = subprocess.run(
            ["bash", str(GITHUB_SECURITY), "--dry-run", "evanhfw/loker"],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("repos/evanhfw/loker", result.stdout)
        self.assertIn("secret_scanning_push_protection", result.stdout)
        self.assertIn("vulnerability-alerts", result.stdout)
        self.assertIn("automated-security-fixes", result.stdout)


if __name__ == "__main__":
    unittest.main()
