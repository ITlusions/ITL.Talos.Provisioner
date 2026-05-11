"""Tests for `itl-provision register`."""
from __future__ import annotations

import json
from unittest.mock import patch

from click.testing import CliRunner

from itl_provisioner.cli import cli


def _invoke(runner: CliRunner, *args):
    return runner.invoke(cli, list(args), catch_exceptions=False)


class TestRegister:
    def test_register_human_output(self, runner, fake_hw, fake_gpus, fake_reg_response):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.read_tpm_ek", return_value=("fp123", b"")),
            patch("itl_provisioner.cli.register", return_value=fake_reg_response),
        ):
            result = _invoke(
                runner, "register-node",
                "--role", "worker-app",
                "--profile", "itl-standard",
                "--reg-url", "https://reg.example.com",
            )
        assert result.exit_code == 0
        assert "mach-abc123" in result.output
        assert "Registration successful" in result.output

    def test_register_json_output(self, runner, fake_hw, fake_gpus, fake_reg_response):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.read_tpm_ek", return_value=("fp123", b"")),
            patch("itl_provisioner.cli.register", return_value=fake_reg_response),
        ):
            result = _invoke(
                runner, "register-node", "--json",
                "--role", "worker-app",
                "--profile", "itl-standard",
                "--reg-url", "https://reg.example.com",
            )
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["machine_id"] == "mach-abc123"
        assert data["iso_url"].startswith("https://")

    def test_register_invalid_profile(self, runner, fake_hw, fake_gpus):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.read_tpm_ek", return_value=("fp123", b"")),
        ):
            result = runner.invoke(
                cli,
                ["register-node", "--profile", "nonexistent-profile",
                 "--role", "worker-app", "--reg-url", "https://reg.example.com"],
            )
        assert result.exit_code != 0
        assert "nonexistent-profile" in result.output or result.exception is not None
