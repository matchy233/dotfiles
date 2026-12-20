from pathlib import Path
import unittest

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "scripts/chezmoi-git.py"


class ChezmoiGitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)

    def test_parses_subcommand_and_dash_c_directory(self) -> None:
        base = Path("/workspace").resolve()
        sub, repo_dir = self.script.parse_subcommand_and_dir(
            ["-C", "dotfiles", "--no-pager", "-c", "color.ui=auto", "pull", "--rebase"],
            base,
        )
        self.assertEqual(sub, "pull")
        self.assertEqual(repo_dir, (base / "dotfiles").resolve())

    def test_parses_attached_dash_c_and_non_pull(self) -> None:
        base = Path("/workspace").resolve()
        sub, repo_dir = self.script.parse_subcommand_and_dir(["-Crepo", "status", "--short"], base)
        self.assertEqual(sub, "status")
        self.assertEqual(repo_dir, (base / "repo").resolve())

    def test_extracts_repo_name_from_https_and_ssh_urls(self) -> None:
        for url, expected in [
            ("https://github.com/matchy233/dotfiles.git", "dotfiles"),
            ("https://github.com/unclebob/dryer/", "dryer"),
            ("git@github.com:matchy233/crapper.git", "crapper"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.script.repo_name_from_url(url), expected)


if __name__ == "__main__":
    unittest.main()
