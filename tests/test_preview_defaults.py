"""Default previews leave target files, history, approvals and helper state untouched."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from conftest import repo_with_remote, run
from test_setup import interact


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None, p.stat().st_mode)
            for p in root.rglob("*") if not p.is_symlink()}


def test_removed_init_creates_nothing(home: Path) -> None:
    before = snapshot(home)
    assert run("init", "-y") == 2
    assert run("init", "--discover") == 2
    assert snapshot(home) == before


def test_setup_declined_changes_nothing(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """setup asks once (spec 21); a no leaves every file as it was."""
    remaining = interact(monkeypatch, ["Fixture", "fixture@local.test"], [True, False, False])
    before = snapshot(home)
    assert run("setup") == 1
    assert snapshot(home) == before
    assert all(not answers for answers in remaining)


def test_apply_and_uninstall_default_do_not_change_files(cfg, home: Path) -> None:
    cfg(apply=False)
    before = snapshot(home)
    assert run("apply") == 1 and snapshot(home) == before    # setup -n: 1 while something is to do
    assert run("apply", "-y") == 0
    before = snapshot(home)
    assert run("uninstall") == 0 and snapshot(home) == before


def test_pin_and_unpin_preview_and_explicit_write(cfg, tmp_path: Path) -> None:
    cfg()
    repo = repo_with_remote(tmp_path, "repo", "git@github.com:corp-org/repo.git")
    before = snapshot(repo)
    assert run("pin", str(repo)) == 0 and snapshot(repo) == before
    assert run("pin", "-y", str(repo)) == 0
    before = snapshot(repo)
    assert run("unpin", str(repo)) == 0 and snapshot(repo) == before
    assert run("unpin", "-y", str(repo)) == 0
    assert not (repo / ".git/git-identities").exists()


@pytest.mark.parametrize("command", ["agent", "mcp", "guard"])
def test_uninstall_previews_never_create_undo(cfg, home: Path, command: str, capsys) -> None:
    cfg()
    assert run("setup", "-y", "--agent", "claude") == 0
    capsys.readouterr()
    before = snapshot(home)
    assert run(command, "uninstall", "--json") == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert snapshot(home) == before


@pytest.mark.parametrize("command", ["agent", "mcp", "guard"])
def test_json_write_requires_yes_even_on_a_terminal(cfg, home: Path, monkeypatch, capsys, command: str) -> None:
    cfg()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    before = snapshot(home)
    assert run(command, "uninstall", "--write", "--json") == 2
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and "needs -y" in result["error"]
    assert snapshot(home) == before
