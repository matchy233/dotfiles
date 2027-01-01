import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


SCRIPT = Path(__file__).absolute().parents[1] / "home/.chezmoiscripts/run_before_00-install-age.py"


def release_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name in ("age", "age-keygen"):
            info = tarfile.TarInfo(f"age/{name}")
            info.size = len(name)
            archive.addfile(info, io.BytesIO(name.encode()))
    return buffer.getvalue()


class Machine:
    """A PATH, the programs on it with their versions, and the commands run."""

    def __init__(self, home: Path, programs: dict[str, str], installs: str = "v1.4.0") -> None:
        self.home = home
        self.programs = dict(programs)
        self.installs = installs
        self.commands: list[list[str]] = []
        self.failing: set[str] = set()

    def which(self, name: str, path: str | None = None) -> str | None:
        local = self.home / ".local/bin" / name
        if local.is_file():
            return str(local)
        return f"/bin/{name}" if name in self.programs else None

    def run(self, command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        program = Path(command[0]).name
        if command[1:] == ["--version"]:
            if Path(command[0]).is_relative_to(self.home):
                if not Path(command[0]).is_file():
                    raise FileNotFoundError(command[0])
                return subprocess.CompletedProcess(command, 0, self.installs)
            return subprocess.CompletedProcess(command, 0, self.programs[program])
        self.commands.append([program, *command[1:]])
        if program in self.failing:
            if kwargs.get("check"):
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 1, "")
        if command[1] == "install":
            self.programs["age"] = self.installs
        return subprocess.CompletedProcess(command, 0, "")


class InstallAgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def apply(
        self,
        machine: Machine,
        system: str,
        download: object = None,
        os_release: str = "",
    ) -> str:
        release_file = self.home / "os-release"
        if os_release:
            release_file.write_text(os_release, encoding="utf-8")
        with (
            mock.patch.object(self.script.sys, "platform", system),
            mock.patch.object(self.script.platform, "machine", return_value="x86_64"),
            mock.patch.object(self.script.Path, "home", return_value=self.home),
            mock.patch.object(self.script.shutil, "which", machine.which),
            mock.patch.object(self.script.subprocess, "run", machine.run),
            mock.patch.object(self.script.urllib.request, "urlopen", side_effect=download),
            mock.patch.object(self.script, "OS_RELEASE", release_file),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(self.script.main(), 0)
        return " ".join(str(call.args[0]) for call in printed.call_args_list)

    def github(self, digest: str | None = None):
        archive = release_archive()
        asset = {
            "name": "age-v1.4.0-linux-amd64.tar.gz",
            "browser_download_url": "https://example.invalid/age.tar.gz",
            "digest": digest or "sha256:" + hashlib.sha256(archive).hexdigest(),
        }
        proof = {**asset, "name": asset["name"] + ".proof"}
        release = json.dumps({"assets": [proof, asset]}).encode()
        return lambda url, **_kwargs: io.BytesIO(archive if url.endswith(".tar.gz") else release)

    def test_current_age_is_left_alone(self) -> None:
        for system in ("win32", "darwin", "linux"):
            machine = Machine(self.home, {"age": "v1.3.0", "scoop": ""})
            self.assertEqual(self.apply(machine, system), "")
            self.assertEqual(machine.commands, [])

    def test_new_windows_machine_installs_from_scoop_extras(self) -> None:
        machine = Machine(self.home, {"scoop": ""})
        self.assertEqual(self.apply(machine, "win32"), "")
        self.assertEqual(machine.commands, [["scoop", "bucket", "add", "extras"], ["scoop", "install", "age"]])

    def test_new_mac_installs_with_homebrew(self) -> None:
        machine = Machine(self.home, {"brew": ""})
        self.assertEqual(self.apply(machine, "darwin"), "")
        self.assertEqual(machine.commands, [["brew", "install", "age"]])

    def test_linux_replaces_the_old_apt_age_with_the_verified_release(self) -> None:
        machine = Machine(self.home, {"age": "1.2.1"})
        self.assertEqual(self.apply(machine, "linux", self.github()), "")
        for name in ("age", "age-keygen"):
            self.assertEqual((self.home / ".local/bin" / name).read_text(), name)
        self.assertTrue((self.home / ".local/bin/age").stat().st_mode & 0o100)

    def test_nixos_skips_github_download_and_points_to_nixos_config(self) -> None:
        machine = Machine(self.home, {})
        output = self.apply(machine, "linux", os_release='ID=nixos\n')
        self.assertIn("pkgs.age", output)
        self.assertEqual(machine.commands, [])
        self.assertFalse((self.home / ".local/bin/age").exists())

    def test_failed_install_is_reported_without_failing_apply(self) -> None:
        cases = [
            ("linux", self.github(digest="sha256:0"), "checksum"),
            ("linux", OSError("offline"), "offline"),
            ("win32", None, "not on PATH"),
            ("darwin", None, "not on PATH"),
        ]
        for system, download, message in cases:
            self.assertIn(message, self.apply(Machine(self.home, {}), system, download))
            self.assertFalse((self.home / ".local/bin/age").exists())


if __name__ == "__main__":
    unittest.main()
