"""CLI 契约：版本串、配置目录解析、退出码。"""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gateway_kit import version
from gateway_kit.cli import main
from gateway_kit.errors import GatewayError
from gateway_kit.paths import KIT_ROOT, find_config_dir


class VersionTest(unittest.TestCase):
    def test_env_overrides_version_and_commit(self):
        env = {"GATEWAY_KIT_VERSION": "9.9.9", "GATEWAY_KIT_COMMIT": "abc1234"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(version.read_version(), "9.9.9")
            self.assertEqual(version.read_commit(), "abc1234")

    def test_version_file_is_semver(self):
        self.assertRegex(version.read_version(), r"^\d+\.\d+\.\d+$")

    def test_missing_version_file_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(version.read_version(Path(tmp)), "0.0.0")


class FindConfigDirTest(unittest.TestCase):
    def test_finds_gateway_subdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "gateway"
            config.mkdir()
            (config / "machine.toml").write_text("schema = 1\n", encoding="utf-8")
            self.assertEqual(find_config_dir(None, root), config.resolve())

    def test_finds_current_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "machine.toml").write_text("schema = 1\n", encoding="utf-8")
            self.assertEqual(find_config_dir(None, root), root.resolve())

    def test_returns_none_without_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(find_config_dir(None, Path(tmp)))

    def test_explicit_missing_dir_fails(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(GatewayError):
            find_config_dir(Path(tmp) / "absent", Path(tmp))

    def test_explicit_dir_without_manifest_fails(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(GatewayError):
            find_config_dir(Path(tmp), Path(tmp))


class CliTest(unittest.TestCase):
    def test_cli_version(self):
        executable = KIT_ROOT / "bin" / "gateway"
        self.assertTrue(os.access(executable, os.X_OK), "bin/gateway 需要可执行位")
        proc = subprocess.run(
            [str(executable), "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(proc.stdout.strip(), r"^gateway-kit \d+\.\d+\.\d+ \S+$")

    def test_check_rejects_empty_config_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = main(["--config-dir", tmp, "check"])
        self.assertEqual(code, 1)
        self.assertIn("machine.toml", stderr.getvalue())

    def test_missing_argument_exits_2(self):
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            main(["new-service"])
        self.assertEqual(ctx.exception.code, 2)

    def test_unknown_command_exits_2(self):
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            main(["nope"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
