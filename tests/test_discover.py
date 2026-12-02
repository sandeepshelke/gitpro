"""discover.collect, what gitpro setup learns identities from (spec 04 §10; spec 22 §5.3). The
`discover` command and `init --discover` went in 0.5.0, with --history and --online (spec 22 §10.4).

Every test runs in a temporary HOME with a PATH that holds only git: the real shell history, editor
recents and ~/.ssh are never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from conftest import DEFAULT_CONFIG, git, write_config

from gitpro import discover

SETUP_SOURCES = ("vscode", "jetbrains", "ssh", "includeif", "repos")    # what learn.learn reads


@pytest.fixture(autouse=True)
def sandbox(home, tmp_path, monkeypatch):
    """PATH = a private bin dir holding only git (fake_bin goes in front of it); no shell-history or
    XDG variables from the real environment."""
    sysbin = tmp_path / "sysbin"
    sysbin.mkdir()
    (sysbin / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(sysbin))
    for var in ("HISTFILE", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "GH_TOKEN", "GITHUB_TOKEN", "GITLAB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    return sysbin


def disc(*sources: str, home: Path | None = None, config_path: Path | None = None) -> dict:
    """collect over the sources learn reads (or these)."""
    return discover.collect(sources or SETUP_SOURCES, home=home, config_path=config_path)


def owners_of(d: dict) -> dict:
    return {(h["host"], o["owner"]): o for h in d["hosts"] for o in h["owners"]}


def mkrepo(path: Path, url: str | None = None, **local) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True, timeout=60)
    if url:
        git(path, "remote", "add", "origin", url)
    for k, v in local.items():
        git(path, "config", f"user.{k}", v)
    return path


# ---------------------------------------------------------------- 4-5 editor recents (1-3, shell history, went in 0.5.0)

def vscdb(path: Path, entries) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
    con.execute("INSERT INTO ItemTable VALUES (?, ?)",
                ("history.recentlyOpenedPathsList", json.dumps({"entries": entries})))
    con.execute("INSERT INTO ItemTable VALUES (?, ?)", ("other.key", "x"))
    con.commit()
    con.close()
    return path


def test_vscode_recents(home, tmp_path):  # 4
    work = home / "my work"                                   # a space in the root
    mkrepo(work / "z", "git@github.com:corp-org/z.git")
    (home / "notes").mkdir()
    db = vscdb(home / ".config/Code/User/globalStorage/state.vscdb", [
        {"folderUri": (work / "z").as_uri()},
        {"folderUri": (home / "notes").as_uri()},
        {"folderUri": "vscode-remote://ssh-remote%2Bbox/home/u/x"},
        {"fileUri": (home / "notes/todo.md").as_uri()},
    ])
    before = db.stat()
    d = disc()
    assert owners_of(d)[("github.com", "corp-org")]["repos"] == 1
    assert [r["path"] for r in d["roots"]] == [str(work)]
    v = d["sources"]["vscode"]
    assert v["remote_entries"] == 1 and v["entries"] == 2 and v["files"] == [str(db)]
    after = db.stat()
    assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
    assert sorted(p.name for p in db.parent.iterdir()) == ["state.vscdb"]


def test_vscode_bad_db_warns(home):
    db = home / ".config/Code/User/globalStorage/state.vscdb"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"not a database")
    assert any(w.startswith("vscode: could not read recents") for w in disc()["warnings"])


def test_jetbrains_recents(home):  # 5
    mkrepo(home / "proj", "git@github.com:me/proj.git")
    (home / "other/notproj").mkdir(parents=True)
    xml = home / ".config/JetBrains/IntelliJIdea2024.1/options/recentProjects.xml"
    xml.parent.mkdir(parents=True)
    xml.write_text("""<application>
  <component name="RecentProjectsManager">
    <option name="additionalInfo">
      <map>
        <entry key="$USER_HOME$/proj"><value><RecentProjectMetaInfo /></value></entry>
        <entry key="$USER_HOME$/other/notproj"><value><RecentProjectMetaInfo /></value></entry>
      </map>
    </option>
  </component>
</application>
""")
    d = disc()
    assert set(owners_of(d)) == {("github.com", "me")}
    assert owners_of(d)[("github.com", "me")]["sources"] == ["jetbrains"]
    assert [r["path"] for r in d["roots"]] == [str(home)]
    assert d["sources"]["jetbrains"]["files"] == [str(xml)]


# ---------------------------------------------------------------- 6 ssh config

@pytest.fixture
def never_open(monkeypatch):
    """Once armed (never_open[0] holds the names), fail the test when any file with one of those names
    is opened through open, io.open or os.open."""
    import builtins
    import io
    names: set = set()
    opened: list = []

    def guard(real):
        def wrapper(file, *a, **k):
            if (names and isinstance(file, (str, bytes, os.PathLike))
                    and Path(os.fsdecode(file)).name in names):
                opened.append(os.fsdecode(file))
                raise AssertionError(f"opened {file}")
            return real(file, *a, **k)
        return wrapper
    for mod, attr in ((builtins, "open"), (io, "open"), (os, "open")):
        monkeypatch.setattr(mod, attr, guard(getattr(mod, attr)))
    yield names, opened
    assert opened == []


def test_ssh_config(home, capsys, never_open):  # 6
    ssh = home / ".ssh"
    (ssh / "work").mkdir(parents=True)
    (ssh / "config").write_text(
        "Include config.d/*\nInclude work/*.conf\n\n"
        "Host github.com\n  IdentityFile ~/.ssh/id_default\n\n"
        "# BEGIN gitpro -- keep first\nHost github-managed\n  HostName github.com\n"
        "  IdentityFile ~/.ssh/id_managed\n# END gitpro\n\n"
        "Host box\n  HostName box.lan\n  User me\n")
    (ssh / "work/corp.conf").write_text("Host github-work\n  HostName github.com\n  IdentityFile ~/.ssh/id_work\n")
    (ssh / "id_work").write_text("PRIVATE KEY MUST NOT BE READ")
    (ssh / "id_work").chmod(0)                       # and never_open fails the test on any attempt
    (ssh / "id_work.pub").write_text("ssh-ed25519 AAAA me@corp.test\n")
    never_open[0].update({"id_work", "id_default", "id_managed"})
    d = disc()
    assert [a["alias"] for a in d["aliases"]] == ["github-work"]     # not github-managed (gitpro's), not box
    a = d["aliases"][0]
    assert a["host"] == "github.com" and a["key"] == "~/.ssh/id_work" and a["user"] is None and a["port"] is None
    assert d["sources"]["ssh"]["files"] == [str(ssh / "config"), str(ssh / "work/corp.conf")]
    assert d["sources"]["ssh"]["aliases"] == 1


def test_ssh_include_star_never_opens_keys(home, capsys, never_open):
    ssh = home / ".ssh"
    ssh.mkdir()
    (ssh / "config").write_text("Include ~/.ssh/*\nInclude *\n")
    for name in ("id_ed25519", "known_hosts", "authorized_keys", "corp.pem", "corp.key", "signer"):
        (ssh / name).write_text("Host leaked\n  HostName github.com\n")
    (ssh / "id_ed25519.pub").write_text("ssh-ed25519 AAAA me@corp.test\n")
    (ssh / "signer.pub").write_text("ssh-ed25519 AAAA me@corp.test\n")   # signer has a .pub: a key
    (ssh / "deploy").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nHost leaked2\n  HostName github.com\n")
    (ssh / "extra").write_text("Host gh-extra\n  HostName github.com\n")
    never_open[0].update({"id_ed25519", "known_hosts", "authorized_keys", "corp.pem", "corp.key", "signer",
                          "id_ed25519.pub"})
    d = disc("ssh")
    assert [a["alias"] for a in d["aliases"]] == ["gh-extra"]
    assert d["sources"]["ssh"]["files"] == [str(ssh / "config"), str(ssh / "extra")]


@pytest.mark.parametrize("hostname,forge", [("ssh.github.com", "github.com"), ("altssh.gitlab.com", "gitlab.com")])
def test_ssh_port_443_alias_maps_to_the_forge(home, tmp_path, capsys, hostname, forge):
    (home / ".ssh").mkdir()
    (home / ".ssh/config").write_text(f"Host {forge}\n  Hostname {hostname}\n  Port 443\n"
                                      f"Host fg443\n  Hostname {hostname}\n  Port 443\n  IdentityFile ~/.ssh/id_x\n")
    root = home / "src"
    mkrepo(root / "a", "git@fg443:corp-org/a.git", email="me@corp.test", name="Me")
    mkrepo(root / "b", f"https://{forge}/corp-org/b.git", email="me@corp.test", name="Me")
    mkrepo(root / "c", "https://fg443/other/c.git")          # https never goes through ssh aliases
    write_config(home, f'[default]\n[scan]\nroots = ["{root}"]\n')
    d = disc()
    seen = owners_of(d)
    assert seen[(forge, "corp-org")]["repos"] == 2 and ("fg443", "other") in seen
    assert d["aliases"] == []                                 # port 443 to the forge is not an alias


def test_ssh_alias_joins_repo(home, tmp_path):
    ssh = home / ".ssh"
    ssh.mkdir()
    (ssh / "config").write_text("Host github-work\n  HostName github.com\n  User git\n  Port 2222\n"
                                "  IdentityFile ~/.ssh/id_work\n")
    root = tmp_path / "src"
    mkrepo(root / "app", "git@github-work:corp-org/app.git", email="me@corp.test", name="Work Me")
    mkrepo(root / "mine", "git@github.com:me/mine.git", email="me@personal.test")
    write_config(home, f'[default]\n[scan]\nroots = ["{root}"]\n')
    d = disc()
    seen = owners_of(d)
    assert ("github.com", "corp-org") in seen                 # the alias host was mapped back
    assert seen[("github.com", "corp-org")]["aliases"] == {"github-work": 1} and seen[("github.com", "me")]["aliases"] == {}
    [a] = d["aliases"]
    assert a["alias"] == "github-work" and a["key"] == "~/.ssh/id_work" and a["user"] == "git"
    assert a["port"] == 2222 and a["used_by"] == ["corp-org"]


# ---------------------------------------------------------------- 7 includeIf

def test_includeif(home):  # 7
    (home / ".gitconfig").write_text('[includeIf "gitdir:~/work/"]\n\tpath = ~/.gitconfig-work\n'
                                     '[includeIf "hasconfig:remote.*.url:git@gitlab.com:grp/**"]\n'
                                     '\tpath = .gitconfig-grp\n')
    (home / ".gitconfig-work").write_text('[user]\n\tname = Wörk \\"Me\\" O\'Neil\n\temail = me@corp.test\n')
    (home / ".gitconfig-grp").write_text('[user]\n\tname = Grp Me\n\temail = me@grp.test\n')
    mkrepo(home / "work/app", "git@github.com:corp-org/app.git")
    d = disc()
    assert d["sources"]["includeif"]["rules"] == 2
    assert str(home / "work") in [r["path"] for r in d["roots"]]
    seen = owners_of(d)
    assert seen[("github.com", "corp-org")]["emails"] == {"me@corp.test": 1}
    assert seen[("github.com", "corp-org")]["names"] == {'Wörk "Me" O\'Neil': 1}
    assert ("gitlab.com", "grp") in seen                    # from the hasconfig rule alone


# ---------------------------------------------------------------- 8 repos on disk

def test_repos_local_email_and_depth(home, tmp_path):  # 8
    root = tmp_path / "src"
    mkrepo(root / "app", "git@github.com:corp-org/app.git", email="me@corp.test")
    mkrepo(root / "a/b/c/deep", "git@github.com:corp-org/deep.git", email="deep@corp.test")
    mkrepo(root / "a/b/ok", "https://github.com/corp-org/ok", email="me@corp.test")
    write_config(home, f'[default]\n[scan]\nroots = ["{root}"]\n')
    d = disc()
    corp = owners_of(d)[("github.com", "corp-org")]
    assert corp["repos"] == 2 and corp["emails"] == {"me@corp.test": 2}    # deep is past the depth limit
    assert d["sources"]["repos"]["count"] == 2
    assert d["sources"]["repos"]["roots"] == [str(root)]


# ---------------------------------------------------------------- 9 existing config

def test_existing_config(home, tmp_path):  # 9
    root = tmp_path / "src"
    mkrepo(root / "app", "git@github.com:corp-org/app.git", email="me@corp.test")
    mkrepo(root / "x", "git@github.com:someone/x.git", email="me@corp.test")
    write_config(home, DEFAULT_CONFIG + f'\n[scan]\nroots = ["{root}"]\n')
    d = disc()
    seen = owners_of(d)
    assert seen[("github.com", "corp-org")]["in_config"] is True
    assert seen[("github.com", "corp-org")]["config_id"] == "work-github"
    assert seen[("github.com", "someone")]["in_config"] is False


def test_broken_config_is_ignored_with_warning(home):
    write_config(home, "[default]\nbogus = 1\n")
    assert any("identities are ignored" in w for w in disc()["warnings"])


# ---------------------------------------------------------------- 13 empty home (10-12 and 14-15: --online,
# init --discover and the command's usage errors, went in 0.5.0)

def test_empty_home(home):  # 13
    d = disc()
    assert d["hosts"] == [] and d["aliases"] == [] and d["roots"] == [] and d["warnings"] == []
    assert not (home / ".config").exists()             # nothing written


# ---------------------------------------------------------------- sanitise

@pytest.mark.parametrize("url,want", [
    ("git@github.com:corp-org/a.git", "git@github.com:corp-org/a.git"),
    ("https://me@github.com/me/y?x=1#frag", "https://github.com/me/y"),
    ("https://me:pw@github.com/me/y", "https://github.com/me/y"),
    ("ssh://git@host.test:2222/grp/sub/r.git", "ssh://host.test:2222/grp/sub/r.git"),
    ("bad user@github.com:me/x", None),
    ("weird$user@github.com:me/x", "github.com:me/x"),
    ("https://x-access-token:abc@github.com/o/r", None),
    ("https://github.com/o/r?token=glpat-abcdefghijklmnopqrst", None),
    ("me:pw@github.com:o/r", None),
    ("file:///home/me/repo", None),
    ("/srv/git/repo.git", None),
    ("https://github.com/onlyowner", None),
])
def test_sanitise(url, want):
    assert discover.sanitise(url) == want


# ---------------------------------------------------------------- QA round 1 fixes

def test_repos_walks_home_when_nothing_else_names_roots(home):
    mkrepo(home / "code/proj", "git@github.com:me/proj.git")
    mkrepo(home / ".cache/x/hidden", "git@github.com:hidden/r.git")
    mkrepo(home / "Library/x/mac", "git@github.com:mac/r.git")
    mkrepo(home / "a/b/c/deep", "git@github.com:deep/r.git")              # depth 4
    d = disc()
    assert set(owners_of(d)) == {("github.com", "me")}
    assert d["sources"]["repos"]["roots"] == [str(home)]


def test_roots_in_temp_dirs_or_missing_are_not_suggested(home, tmp_path):
    mkrepo(tmp_path / "scratch/r", "git@github.com:tmpown/r.git")
    vscdb(home / ".config/Code/User/globalStorage/state.vscdb",
          [{"folderUri": (tmp_path / "scratch/r").as_uri()}])
    d = disc()
    assert ("github.com", "tmpown") in owners_of(d)
    assert d["roots"] == []


def test_owners_differing_in_case_merge(home):
    mkrepo(home / "w/a", "git@github.com:Corp-Org/a.git", email="me@corp.test")
    mkrepo(home / "w/b", "git@github.com:Corp-Org/b.git", email="me@corp.test")
    mkrepo(home / "w/c", "https://github.com/corp-org/c.git", email="me@corp.test")
    d = disc()
    assert list(owners_of(d)) == [("github.com", "Corp-Org")]
    assert owners_of(d)[("github.com", "Corp-Org")]["repos"] == 3


def test_collect_uses_the_home_given(home, tmp_path):
    other = tmp_path / "other"
    mkrepo(other / "w/r", "git@github.com:own/r.git")
    vscdb(other / ".config/Code/User/globalStorage/state.vscdb", [{"folderUri": (other / "w/r").as_uri()}])
    d = disc(home=other)
    assert ("github.com", "own") in owners_of(d) and [r["path"] for r in d["roots"]] == [str(other / "w")]


def test_unreadable_vscdb_is_skipped_silently(home):
    db = vscdb(home / ".config/Code/User/globalStorage/state.vscdb", [])
    db.chmod(0)
    d = disc()
    assert d["warnings"] == [] and d["sources"]["vscode"]["files"] == []


def test_missing_home_skips_includeif_quietly(home, tmp_path):
    d = disc(home=tmp_path / "nohome")
    assert d["warnings"] == [] and d["sources"]["includeif"] == {"rules": 0}


@pytest.mark.parametrize("pattern", ["me:hunter2pw@github.com:corp/**", "ssh://me:hunter2pw@github.com/corp/**"])
def test_includeif_scp_pattern_password_not_shown(home, capsys, pattern):
    (home / ".gitconfig").write_text(f'[includeIf "hasconfig:remote.*.url:{pattern}"]\n\tpath = ~/.gc-corp\n')
    (home / ".gc-corp").write_text("[user]\n\tname = C\n\temail = c@corp.test\n")
    d = disc()
    assert ("github.com", "corp") in owners_of(d)
    assert "hunter2pw" not in json.dumps(d)
