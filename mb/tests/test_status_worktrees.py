from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from mb import status as status_mod


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "main-repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / "a.txt").write_text("a\n")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-m", "first")
    return root


def test_no_linked_worktrees_is_empty(repo: Path) -> None:
    assert status_mod._linked_worktrees(repo) == []


def test_not_a_repo_is_empty(tmp_path: Path) -> None:
    assert status_mod._linked_worktrees(tmp_path) == []


def test_merged_and_unmerged_worktrees(repo: Path, tmp_path: Path) -> None:
    done = tmp_path / "wt-done"
    open_ = tmp_path / "wt-open"
    _git(repo, "worktree", "add", "-b", "lane/done", str(done))
    (done / "b.txt").write_text("b\n")
    _git(done, "add", "b.txt")
    _git(done, "commit", "-m", "done work")
    _git(repo, "merge", "--ff-only", "lane/done")
    _git(repo, "worktree", "add", "-b", "lane/open", str(open_))
    (open_ / "c.txt").write_text("c\n")
    _git(open_, "add", "c.txt")
    _git(open_, "commit", "-m", "open work")

    facts = status_mod._linked_worktrees(repo)
    by_branch = {item["branch"]: item for item in facts}

    assert set(by_branch) == {"lane/done", "lane/open"}
    assert str(repo.resolve()) not in {Path(i["path"]).resolve().as_posix() for i in facts}
    assert by_branch["lane/done"]["merged"] == "yes"
    assert by_branch["lane/open"]["merged"] == "no"
    for item in facts:
        assert set(item) == {
            "path",
            "branch",
            "head",
            "age_days",
            "age_source",
            "size_gb",
            "merged",
            "prunable",
        }
        assert item["age_source"] == "commit"
        assert item["age_days"] == 0
        assert isinstance(item["size_gb"], float)
        assert item["prunable"] is False


def test_size_failure_gives_null(repo: Path, tmp_path: Path, monkeypatch) -> None:
    _git(repo, "worktree", "add", "-b", "lane/x", str(tmp_path / "wt-x"))
    real = status_mod._run_command

    def fake(args, cwd=None, timeout=3.0, input=None):
        if args and args[0] == "du":
            return {"ok": False, "returncode": 124, "stdout": "", "stderr": "timed out"}
        return real(args, cwd=cwd, timeout=timeout, input=input)

    monkeypatch.setattr(status_mod, "_run_command", fake)
    facts = status_mod._linked_worktrees(repo)
    assert len(facts) == 1
    assert facts[0]["size_gb"] is None


def test_report_includes_linked_worktrees(repo: Path, tmp_path: Path) -> None:
    _git(repo, "worktree", "add", "-b", "lane/y", str(tmp_path / "wt-y"))
    report = status_mod.run(str(repo), update_marker=False)
    assert [i["branch"] for i in report["linked_worktrees"]] == ["lane/y"]
