from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).absolute().parents[1]
SETUP = ROOT / "setup.ps1"


class WindowsSetupTest(unittest.TestCase):
    def test_setup_parses_when_native_powershell_is_available(self) -> None:
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if powershell is None:
            self.skipTest("native PowerShell is unavailable")

        command = (
            "$errors = $null; "
            "[void][System.Management.Automation.Language.Parser]::ParseFile("
            f"'{SETUP}', [ref]$null, [ref]$errors); "
            "if ($errors.Count -gt 0) { $errors | ForEach-Object { "
            "Write-Error $_ }; exit 1 }"
        )
        subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            check=True,
            capture_output=True,
            text=True,
        )


if __name__ == "__main__":
    unittest.main()
