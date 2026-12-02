"""QA review of package 04 (discover): adversarial cases the main suite does not cover, now through
discover.collect (the command went in 0.5.0; so did its shell-history source, which most of the secret
cases read).

The first group pins behaviour that held at review (read-only state.vscdb, odd ssh configs). The
second group covers one bug each found in review; they were xfail(strict=True) until the bugs were
fixed and now pass.
"""
from __future__ import annotations

import json
import sqlite3

from conftest import write_config
from test_discover import disc, mkrepo, owners_of, sandbox, vscdb  # noqa: F401


# ---------------------------------------------------------------- holds today

def test_qa_vscdb_family_and_locked_wal_db_stay_untouched(home):
    for i, (base, app) in enumerate([(".config", "Code - Insiders"), (".config", "VSCodium"),
                                      ("Library/Application Support", "Cursor")]):
        mkrepo(home / f"w{i}/r", f"git@github.com:own{i}/r.git")
        vscdb(home / base / app / "User/globalStorage/state.vscdb", [{"folderUri": (home / f"w{i}/r").as_uri()}])
    # VS Code itself with the db in WAL mode and a writer holding an exclusive lock
    db = home / ".config/Code/User/globalStorage/state.vscdb"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(str(db), isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
    con.execute("BEGIN EXCLUSIVE")
    con.execute("INSERT INTO ItemTable VALUES ('k', 'v')")
    try:
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in home.rglob("state.vscdb*")}
        d = disc()
        after = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in home.rglob("state.vscdb*")}
    finally:
        con.execute("ROLLBACK")
        con.close()
    assert before == after
    assert {("github.com", f"own{i}") for i in range(3)} <= set(owners_of(d))
    assert len(d["sources"]["vscode"]["files"]) == 4


def test_qa_vscdb_that_is_a_directory_is_skipped(home):
    (home / ".config/Code/User/globalStorage/state.vscdb").mkdir(parents=True)
    d = disc()
    assert d["sources"]["vscode"]["files"] == [] and d["warnings"] == []


def test_qa_ssh_include_loop_crlf_fifo_and_broken_links(home):
    import os
    ssh = home / ".ssh"
    (ssh / "config.d").mkdir(parents=True)
    (ssh / "config").write_bytes(b"Include config\r\nInclude config.d/loop\r\n"
                                 b"Host=gh-crlf\r\n\tHostName=github.com\r\n\tIdentityFile=~/.ssh/id_crlf\r\n")
    (ssh / "config.d/loop").write_text("Include ../config\nInclude loop\nHost gh-loop\n HostName gitlab.com\n")
    os.mkfifo(ssh / "config.d/fifo")                       # reading it would hang
    (ssh / "config.d/dangling").symlink_to("/nonexistent/x")
    d = disc("ssh")
    assert [a["alias"] for a in d["aliases"]] == ["gh-crlf", "gh-loop"]
    assert d["aliases"][0]["key"] == "~/.ssh/id_crlf"


# ---------------------------------------------------------------- bugs found in review (fixed)

def test_qa_ssh_over_443_is_not_an_alias(home, tmp_path):
    (home / ".ssh").mkdir()
    (home / ".ssh/config").write_text("Host github.com\n  Hostname ssh.github.com\n  Port 443\n  User git\n")
    root = tmp_path / "src"
    mkrepo(root / "a", "git@github.com:corp-org/a.git", email="me@corp.test", name="Me")
    mkrepo(root / "b", "https://github.com/corp-org/b.git", email="me@corp.test", name="Me")
    write_config(home, f'[default]\n[scan]\nroots = ["{root}"]\n')
    d = disc()
    assert set(owners_of(d)) == {("github.com", "corp-org")}
    assert d["aliases"] == []


def test_qa_includeif_pattern_userinfo_not_shown(home):
    (home / ".gitconfig").write_text('[includeIf "hasconfig:remote.*.url:https://me:hunter2pw@github.com/corp/**"]\n'
                                     "\tpath = ~/.gc-corp\n")
    (home / ".gc-corp").write_text("[user]\n\tname = C\n\temail = c@corp.test\n")
    d = disc()
    assert ("github.com", "corp") in owners_of(d) and "hunter2pw" not in json.dumps(d)
