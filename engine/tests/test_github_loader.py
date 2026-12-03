"""Testy jednostkowe dla modułu `engine.github_loader` (w pełni offline)."""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.github_loader import (
    ClonedRepository,
    GitHubLoader,
    InvalidGitHubUrlError,
    RepositoryCloneError,
)

SAMPLE_COMMIT_HASH = "A1B2C3D4E5F60718293A4B5C6D7E8F9012345678"


class TestGitHubUrlValidation(unittest.TestCase):
    """Weryfikuje ścisłą walidację i kanonizację publicznych adresów URL GitHuba."""

    def test_validate_url_accepts_and_canonicalizes_valid_urls(self) -> None:
        """Poprawne linki HTTPS GitHub są normalizowane do postaci kanonicznej."""
        cases = [
            (
                "https://github.com/example-user/sample-repo",
                "https://github.com/example-user/sample-repo",
            ),
            (
                "https://github.com/example-user/sample-repo.git",
                "https://github.com/example-user/sample-repo",
            ),
            (
                "https://github.com/example-user/sample-repo/",
                "https://github.com/example-user/sample-repo",
            ),
            (
                "  https://GITHUB.COM/User123/my_pkg.py.git/  ",
                "https://github.com/User123/my_pkg.py",
            ),
            (
                "https://github.com/a/b",
                "https://github.com/a/b",
            ),
        ]
        for raw_url, expected in cases:
            with self.subTest(raw_url=raw_url):
                self.assertEqual(GitHubLoader.validate_url(raw_url), expected)

    def test_validate_url_rejects_invalid_or_unsafe_urls(self) -> None:
        """Niepoprawne schematy, domeny, poświadczenia i podścieżki są od razu odrzucane."""
        invalid_urls = [
            "",
            "   ",
            "http://github.com/user/repo",
            "ssh://github.com/user/repo",
            "git://github.com/user/repo.git",
            "git@github.com:user/repo.git",
            "file:///tmp/repo",
            "https://gitlab.com/user/repo",
            "https://www.github.com/user/repo",
            "https://token@github.com/user/repo",
            "https://user:secret@github.com/user/repo",
            "https://github.com:443/user/repo",
            "https://github.com/user/repo?tab=readme",
            "https://github.com/user/repo#section",
            "https://github.com/user/repo/tree/main",
            "https://github.com/user/repo/issues/1",
            "https://github.com/only-owner",
            "https://github.com/",
            "https://github.com/user/.",
            "https://github.com/user/..",
            "https://github.com/user/.git",
            "https://github.com/-leading-dash/repo",
            "https://github.com/trailing-dash-/repo",
            "https://github.com/double--dash/repo",
            "https://github.com/user/repo with spaces",
        ]
        for raw_url in invalid_urls:
            with self.subTest(raw_url=raw_url):
                with self.assertRaises(InvalidGitHubUrlError):
                    GitHubLoader.validate_url(raw_url)

    def test_constructor_rejects_non_positive_timeout(self) -> None:
        """Konstruktor odrzuca niedodatni limit czasu klonowania."""
        with self.assertRaises(ValueError):
            GitHubLoader(timeout_seconds=0)
        with self.assertRaises(ValueError):
            GitHubLoader(timeout_seconds=-10.0)


class TestGitHubLoaderCloning(unittest.TestCase):
    """Weryfikuje płytkie klonowanie, odczyt HEAD i sprzątanie z mockowaniem `git`."""

    def setUp(self) -> None:
        """Tworzy nową instancję loadera przed każdym testem."""
        self.loader = GitHubLoader(timeout_seconds=30.0)

    def test_clone_to_runs_shallow_clone_with_captured_output_and_reads_head(self) -> None:
        """Wywołuje `git clone --depth 1` z capture_output=True i odczytuje `commit_hash`."""
        clone_ok = subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=0,
            stdout="Cloning into ...\n",
            stderr="",
        )
        rev_parse_ok = subprocess.CompletedProcess(
            args=["git", "rev-parse", "HEAD"],
            returncode=0,
            stdout=f"{SAMPLE_COMMIT_HASH}\n",
            stderr="",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            dest = Path(tmp_dir) / "repo"
            with patch(
                "engine.github_loader.subprocess.run",
                side_effect=[clone_ok, rev_parse_ok],
            ) as mock_run:
                cloned = self.loader.clone_to(
                    "https://github.com/example/demo.git",
                    dest,
                )

            self.assertEqual(
                cloned,
                ClonedRepository(
                    path=dest,
                    repo_url="https://github.com/example/demo",
                    commit_hash=SAMPLE_COMMIT_HASH.lower(),
                ),
            )
            self.assertEqual(mock_run.call_count, 2)

            clone_call = mock_run.call_args_list[0]
            self.assertEqual(
                clone_call.args[0],
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--",
                    "https://github.com/example/demo",
                    str(dest),
                ],
            )
            self.assertTrue(clone_call.kwargs["capture_output"])
            self.assertTrue(clone_call.kwargs["text"])
            self.assertFalse(clone_call.kwargs["check"])
            self.assertEqual(clone_call.kwargs["timeout"], 30.0)
            self.assertEqual(clone_call.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(clone_call.kwargs["env"]["GCM_INTERACTIVE"], "never")

            rev_call = mock_run.call_args_list[1]
            self.assertEqual(
                rev_call.args[0],
                ["git", "-C", str(dest), "rev-parse", "HEAD"],
            )
            self.assertTrue(rev_call.kwargs["capture_output"])
            self.assertEqual(rev_call.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_clone_to_handles_git_failure_timeout_and_missing_binary(self) -> None:
        """Błędy procesu `git`, timeout i brak pliku binarnego zgłaszają `RepositoryCloneError`."""
        dest = Path("dummy_dest")

        failed_clone = subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr="fatal: repository not found\n",
        )
        with patch("engine.github_loader.subprocess.run", return_value=failed_clone):
            with self.assertRaises(RepositoryCloneError) as ctx:
                self.loader.clone_to("https://github.com/example/missing", dest)
            self.assertIn("repository not found", str(ctx.exception))

        with patch(
            "engine.github_loader.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["git", "clone"], timeout=30.0),
        ):
            with self.assertRaises(RepositoryCloneError) as ctx:
                self.loader.clone_to("https://github.com/example/slow", dest)
            self.assertIn("Przekroczono limit czasu", str(ctx.exception))

        with patch(
            "engine.github_loader.subprocess.run",
            side_effect=FileNotFoundError("git not found"),
        ):
            with self.assertRaises(RepositoryCloneError) as ctx:
                self.loader.clone_to("https://github.com/example/demo", dest)
            self.assertIn("git", str(ctx.exception))

    def test_read_commit_hash_rejects_failure_and_malformed_output(self) -> None:
        """Niepoprawny wynik `git rev-parse HEAD` zgłasza `RepositoryCloneError`."""
        bad_rc = subprocess.CompletedProcess(
            args=["git", "rev-parse"],
            returncode=128,
            stdout="",
            stderr="fatal: not a git repository",
        )
        with patch("engine.github_loader.subprocess.run", return_value=bad_rc):
            with self.assertRaises(RepositoryCloneError):
                self.loader.read_commit_hash(Path("not_a_repo"))

        bad_hash = subprocess.CompletedProcess(
            args=["git", "rev-parse"],
            returncode=0,
            stdout="not-a-sha\n",
            stderr="",
        )
        with patch("engine.github_loader.subprocess.run", return_value=bad_hash):
            with self.assertRaises(RepositoryCloneError):
                self.loader.read_commit_hash(Path("repo"))

    def test_get_remote_head_commit_returns_lowercase_sha_without_cloning(self) -> None:
        """`get_remote_head_commit` wywołuje `git ls-remote -- <url> HEAD` z krótkim timeoutem."""
        ls_remote_ok = subprocess.CompletedProcess(
            args=["git", "ls-remote"],
            returncode=0,
            stdout=f"{SAMPLE_COMMIT_HASH}\tHEAD\n",
            stderr="",
        )
        with patch("engine.github_loader.subprocess.run", return_value=ls_remote_ok) as mock_run:
            commit_hash = self.loader.get_remote_head_commit(
                "https://github.com/example/demo.git/"
            )

        self.assertEqual(commit_hash, SAMPLE_COMMIT_HASH.lower())
        mock_run.assert_called_once()
        call_args = mock_run.call_args
        self.assertEqual(
            call_args.args[0],
            ["git", "ls-remote", "--", "https://github.com/example/demo", "HEAD"],
        )
        self.assertEqual(call_args.kwargs["timeout"], 10.0)
        self.assertEqual(call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(call_args.kwargs["env"]["GCM_INTERACTIVE"], "never")

    def test_get_remote_head_commit_fails_fast_on_errors_and_invalid_output(self) -> None:
        """Błędny URL, błąd Git, timeout lub uszkodzone wyjście `ls-remote` rzucają wyjątek."""
        with patch("engine.github_loader.subprocess.run") as mock_run:
            with self.assertRaises(InvalidGitHubUrlError):
                self.loader.get_remote_head_commit("http://github.com/example/demo")
            mock_run.assert_not_called()

        failed_ls = subprocess.CompletedProcess(
            args=["git", "ls-remote"],
            returncode=128,
            stdout="",
            stderr="fatal: repository not found\n",
        )
        with patch("engine.github_loader.subprocess.run", return_value=failed_ls):
            with self.assertRaises(RepositoryCloneError) as ctx:
                self.loader.get_remote_head_commit("https://github.com/example/private")
            self.assertIn("repository not found", str(ctx.exception))

        empty_ls = subprocess.CompletedProcess(
            args=["git", "ls-remote"],
            returncode=0,
            stdout="\n",
            stderr="",
        )
        with patch("engine.github_loader.subprocess.run", return_value=empty_ls):
            with self.assertRaises(RepositoryCloneError):
                self.loader.get_remote_head_commit("https://github.com/example/empty")

        malformed_ls = subprocess.CompletedProcess(
            args=["git", "ls-remote"],
            returncode=0,
            stdout="not-a-valid-sha\tHEAD\n",
            stderr="",
        )
        with patch("engine.github_loader.subprocess.run", return_value=malformed_ls):
            with self.assertRaises(RepositoryCloneError):
                self.loader.get_remote_head_commit("https://github.com/example/broken")

        with patch(
            "engine.github_loader.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["git", "ls-remote"], timeout=10.0),
        ):
            with self.assertRaises(RepositoryCloneError) as ctx:
                self.loader.get_remote_head_commit("https://github.com/example/slow")
            self.assertIn("Przekroczono limit czasu", str(ctx.exception))

    def test_temporary_clone_removes_readonly_git_files_on_normal_and_error_exit(
        self,
    ) -> None:
        """Context manager usuwa katalog z plikami tylko-do-odczytu `.git` na Windowsie."""

        def fake_clone_to(repo_url: str, destination: Path) -> ClonedRepository:
            pack_dir = destination / ".git" / "objects" / "pack"
            pack_dir.mkdir(parents=True, exist_ok=True)
            readonly_file = pack_dir / "pack-sample.idx"
            readonly_file.write_text("dane binarne pack", encoding="utf-8")
            # Symulacja pliku tylko-do-odczytu tworzonego przez Git na Windowsie.
            os.chmod(readonly_file, stat.S_IREAD)
            return ClonedRepository(
                path=destination,
                repo_url=repo_url,
                commit_hash=SAMPLE_COMMIT_HASH.lower(),
            )

        with patch.object(self.loader, "clone_to", side_effect=fake_clone_to):
            # Scenariusz 1: normalne zakończenie bloku with.
            with self.loader.temporary_clone("https://github.com/example/demo") as cloned:
                temp_root = cloned.path.parent
                self.assertTrue(cloned.path.is_dir())
                self.assertTrue(
                    (cloned.path / ".git" / "objects" / "pack" / "pack-sample.idx").exists()
                )
            self.assertFalse(temp_root.exists())

            # Scenariusz 2: wyjątek wewnątrz bloku with — sprzątanie nadal musi się wykonać.
            captured_root: Path | None = None
            with self.assertRaises(RuntimeError):
                with self.loader.temporary_clone("https://github.com/example/demo") as cloned:
                    captured_root = cloned.path.parent
                    self.assertTrue(captured_root.exists())
                    raise RuntimeError("Symulowany błąd analizy")
            self.assertIsNotNone(captured_root)
            assert captured_root is not None
            self.assertFalse(captured_root.exists())

    def test_temporary_clone_fails_fast_before_creating_temp_directory(self) -> None:
        """Błędny URL jest odrzucany zanim zostanie utworzony katalog tymczasowy."""
        with patch("engine.github_loader.tempfile.mkdtemp") as mock_mkdtemp:
            with self.assertRaises(InvalidGitHubUrlError):
                with self.loader.temporary_clone("http://github.com/example/demo"):
                    pass
            mock_mkdtemp.assert_not_called()

    def test_temporary_clone_uses_custom_base_dir_and_cleans_only_job_subdir(self) -> None:
        """`base_dir` tworzy podkatalog wewnątrz wolumenu i zawsze go usuwa po wyjściu."""

        def fake_clone_to(repo_url: str, destination: Path) -> ClonedRepository:
            destination.mkdir(parents=True, exist_ok=True)
            (destination / "app.py").write_text("x = 1\n", encoding="utf-8")
            return ClonedRepository(
                path=destination,
                repo_url=repo_url,
                commit_hash=SAMPLE_COMMIT_HASH.lower(),
            )

        with tempfile.TemporaryDirectory() as shared_root_str:
            shared_root = Path(shared_root_str) / "shared_repos"
            with patch.object(self.loader, "clone_to", side_effect=fake_clone_to):
                with self.loader.temporary_clone(
                    "https://github.com/example/demo",
                    base_dir=shared_root,
                    world_readable=True,
                ) as cloned:
                    job_root = cloned.path.parent
                    self.assertEqual(job_root.parent.resolve(), shared_root.resolve())
                    self.assertTrue((cloned.path / "app.py").exists())

            # Katalog bazowy wolumenu pozostaje pusty, a podkatalog zadania został usunięty.
            self.assertTrue(shared_root.is_dir())
            self.assertEqual(list(shared_root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
