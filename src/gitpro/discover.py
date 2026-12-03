"""What is on the machine, for gitpro setup to learn identities and [scan] roots from (learn.py).

Sources (spec 04): editor recents (the VS Code family, JetBrains), ~/.ssh/config host aliases,
includeIf rules in the global gitconfig and the repos on disk. It only reads. The `gitpro discover`
command, `init --discover` and the shell-history and gh/glab sources went in 0.5.0 (spec 22 §10.4).

Privacy: remote URLs are sanitised (no userinfo, query or fragment; anything token-like drops the
URL). Private keys, gh's hosts.yml, .netrc and .git-credentials are never opened; of ~/.ssh only
config files and .pub files are read.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

from . import config, files
from .config import EMAIL_RE, HOST_RE, ID_RE, PLACEHOLDER_RE
from .util import tilde

SOURCES = ("vscode", "jetbrains", "ssh", "includeif", "repos")
BUDGET = 5.0            # seconds for the repos source
TIMEOUT = 30            # seconds for each git call
MAX_DEPTH = 3           # how deep `repos` walks under each root
HOME_SKIP = ["~/Library", "~/snap", "~/go/pkg", "__pycache__"]
FORGE_HOSTS = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "dev.azure.com", "ssh.dev.azure.com")
VSCODE_APPS = ("Code", "Code - Insiders", "VSCodium", "Cursor")
VSCODE_KEY = "history.recentlyOpenedPathsList"
_TOKEN_RE = re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
                       r"|glpat-[A-Za-z0-9_-]{15,}|glptt-[A-Za-z0-9_-]{15,}|gldt-[A-Za-z0-9_-]{15,}"
                       r"|x-access-token:|oauth2:|Authorization")
_BAD_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SHOW_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")   # replaced by ? in what is shown
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_SCP = re.compile(r"^(?:([^@/:]+)@)?([^@/:\[\]]+):(.*)$")
_GLOB = re.compile(r"[*?\[]")
# git clone options that take the next word as their value
_BLOCK_MARK = re.compile(r"^# (BEGIN|END) (?:gitpro|git-identities|git_identities\.py)\b")


# ---------------------------------------------------------------- small helpers

def _tilde(path, home: Optional[Path] = None) -> str:
    """path with the home directory (--home, else the real one) shown as ~."""
    return tilde(Path(path) if home is None else path, home)


def _temp_dirs() -> List[str]:
    import tempfile
    out = {"/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp", tempfile.gettempdir()}
    for t in list(out):
        with contextlib.suppress(OSError):
            out.add(os.path.realpath(t))
    return sorted(os.path.normpath(t) for t in out if t)


def _is_ssh_url(url: str) -> bool:
    """scp-like (host:path) or ssh:// URLs, the only ones an ssh Host alias applies to."""
    m = _SCHEME.match(url)
    return m is None or m.group(0)[:-3].lower() in ("ssh", "git+ssh", "ssh+git")


def _under(path: str, root: str) -> bool:
    root = root.rstrip("/")
    return path == root or path.startswith(root + "/") or root == ""


def _usable_name(n: object) -> bool:
    return isinstance(n, str) and bool(n.strip()) and not _CONTROL.search(n) and not re.search(r"[<>]", n)


def _usable_email(e: object) -> bool:
    return (isinstance(e, str) and bool(EMAIL_RE.match(e)) and not _CONTROL.search(e)
            and not PLACEHOLDER_RE.search(e.rsplit("@", 1)[1]))


def _usable_host(h: object) -> bool:
    return isinstance(h, str) and bool(HOST_RE.match(h)) and not PLACEHOLDER_RE.search(h)


def _is_forge(host: str) -> bool:
    return host in FORGE_HOSTS or host.endswith(".visualstudio.com")


def _env(strip=()) -> Dict[str, str]:
    drop = set(strip) | {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"}
    return {k: v for k, v in os.environ.items() if k not in drop}


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = _CONTROL.sub("?", _TOKEN_RE.sub("…", line))
    return line[:200]


# ---------------------------------------------------------------- sanitise

def _clean(url: object) -> Tuple[Optional[str], bool]:
    """(sanitised url or None, whether it was dropped for looking like a secret)."""
    if not isinstance(url, str) or not url:
        return None, False
    if _TOKEN_RE.search(url):
        return None, True
    if _BAD_CHARS.search(url):
        return None, False
    if _SCHEME.match(url):
        try:
            parts = urlsplit(url)
            parts.port  # noqa: B018 -- raises ValueError on a bad port
        except ValueError:
            return None, False
        if parts.scheme.lower() == "file":
            return None, False
        netloc = parts.netloc.rpartition("@")[2]
        if not netloc or "@" in parts.path:
            return None, False
        out = f"{parts.scheme.lower()}://{netloc}{parts.path}"
    else:
        m = _SCP.match(url)
        if not m:
            return None, False
        user, host, path = m.groups()
        path = re.split(r"[?#]", path, maxsplit=1)[0]
        if "@" in path:
            return None, False
        out = (f"{user}@" if user and ID_RE.match(user) else "") + f"{host}:{path}"
    if _TOKEN_RE.search(out):
        return None, True
    from .resolve import parse_url
    host, owner, repo = parse_url(out)
    if not (host and owner and repo and HOST_RE.match(host)):
        return None, False
    return out, False


def sanitise(url: str) -> Optional[str]:
    """url without userinfo, query and fragment (an scp-style ssh user is kept when it is a plain
    name such as git); None when it looks like it holds a secret or has no host/owner/repo."""
    return _clean(url)[0]


# ---------------------------------------------------------------- the collection context

class _Ctx:
    def __init__(self, home: Path):
        self.home = home
        self.warnings: List[str] = []
        self.findings: List[str] = []       # -v lines
        self.owners: Dict[Tuple[str, str], dict] = {}
        self.roots: List[str] = []          # candidate roots
        self.repo_paths: Dict[str, str] = {}  # resolved path -> path as found
        self.ssh_map: Dict[str, dict] = {}  # lowercased ssh Host alias -> entry
        self.include_files: set = set()     # resolved paths of includeIf targets (not gitpro's)
        self.walked = 0
        self.reflog = False                 # setup: also the commit identity of each repo (spec 22 §5.3)
        self.committed = 0                  # repos with commit lines in their reflog

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        print(f"⚠ {msg}", file=sys.stderr, flush=True)

    def note(self, msg: str) -> None:
        self.findings.append(_c(msg))

    def add_root(self, p) -> None:
        p = os.path.normpath(str(p))
        home = str(self.home)
        if p == "/" or _under(home, p) and p != home:   # never / or a parent of the home directory
            return
        if not _under(p, home) and any(_under(p, t) for t in _temp_dirs()):
            return                                       # a clone in /tmp is not a place to scan
        if p not in self.roots:
            self.roots.append(p)

    def rec(self, host: str, owner: str) -> dict:
        """The record of host/owner; owners that differ only in case share one (forges ignore case)."""
        rec = self.owners.setdefault((host, owner.lower()), {
            "repos": set(), "emails": Counter(), "names": Counter(), "paths": [], "aliases": Counter(),
            "rule": None, "sources": set(), "spellings": Counter(),
            "people": Counter()})
        rec["spellings"][owner] += 1
        return rec

    def add_url(self, source: str, url: str, *, path=None, person: Optional[dict] = None) -> None:
        from .resolve import parse_url
        host, owner, repo = parse_url(url)
        if not (host and owner and repo) or _GLOB.search(owner):
            return
        host = host.lower()
        # an ssh Host alias renames the host of ssh remotes only; https://<alias>/ is a real host name
        alias = self.ssh_map.get(host) if _is_ssh_url(url) else None
        if alias:
            host = alias["hostname"].lower()
        rec = self.rec(host, owner)
        rec["sources"].add(source)
        if path is not None:
            rec["paths"].append(os.path.normpath(str(path)))
        if alias and not alias["same_forge"]:
            rec["aliases"][alias["alias"]] += 1
        key = repo.lower()
        if key in rec["repos"]:
            return
        rec["repos"].add(key)
        person = person or {}
        email, name = person.get("user.email"), person.get("user.name")
        if isinstance(email, str) and EMAIL_RE.match(email) and not _CONTROL.search(email):
            rec["emails"][email] += 1
        if isinstance(name, str) and name.strip() and not re.search(r"[\x00-\x08\x0a-\x1f\x7f]", name):
            rec["names"][name.strip()] += 1
            if isinstance(email, str) and EMAIL_RE.match(email) and not _CONTROL.search(email):
                rec["people"][(name.strip(), email)] += 1

    def add_repo(self, source: str, path: Path) -> None:
        try:
            key = str(Path(path).resolve())
        except OSError:
            return
        if key in self.repo_paths:
            return
        self.repo_paths[key] = os.path.normpath(str(path))
        from . import scan
        try:
            repo = scan.inspect(Path(path))
        except (config.ConfigError, OSError, subprocess.SubprocessError, UnicodeError):
            self.note(f"{source}  {_tilde(path, self.home)}  (could not inspect)")
            return
        url = sanitise(repo.remote) if repo.remote else None
        self.note(f"{source}  {_tilde(path, self.home)}  {url or ('(remote not usable)' if repo.remote else '(no remote)')}")
        if url:
            person = self._person(repo)
            if self.reflog:
                from .scan import commit_identity
                found = commit_identity(Path(path))
                if found:
                    self.committed += 1
                    if "user.email" not in person:
                        person = {"user.name": found[0], "user.email": found[1]}
            self.add_url(source, url, path=path, person=person)

    def _person(self, repo) -> dict:
        """user.email/user.name of a repo when they say something about its owner: set in the repo
        itself, or by an includeIf file (not the plain global value every repo shares)."""
        out = {}
        for key in ("user.email", "user.name"):
            if key in repo.local:
                out[key] = repo.local[key]
            elif key in repo.now:
                value, origin = repo.now[key]
                if origin.startswith("file:"):
                    p = Path(origin[5:])
                    p = p if p.is_absolute() else repo.path / p
                    try:
                        if str(p.resolve()) in self.include_files:
                            out[key] = value
                    except OSError:
                        pass
        return out


# ---------------------------------------------------------------- sources


def _vscdb_recents(sqlite3, db: Path):
    uri = "file:" + quote(str(db)) + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True, timeout=1)
    try:
        row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (VSCODE_KEY,)).fetchone()
    finally:
        con.close()
    if row is None:
        return []
    value = row[0]
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    data = json.loads(value)
    if not isinstance(data, dict):
        raise ValueError("unexpected format")
    entries = data.get("entries") or []
    if not isinstance(entries, list):
        raise ValueError("unexpected format")
    return entries


def _vscode(home: Path, ctx: _Ctx) -> Tuple[dict, List[Path]]:
    info = {"files": [], "entries": 0, "remote_entries": 0}
    paths: List[Path] = []
    dbs = [base / app / "User/globalStorage/state.vscdb"
           for base in (home / ".config", home / "Library/Application Support") for app in VSCODE_APPS]
    dbs = [p for p in dbs if p.is_file()]
    if not dbs:
        ctx.note("vscode: state.vscdb not found")
        return info, paths
    try:
        import sqlite3
    except ImportError:
        ctx.warn("vscode: python has no sqlite3 module; skipped")
        return info, paths
    for db in dbs:
        if not os.access(db, os.R_OK):      # unreadable: skipped silently (spec 04 section 7), -v only
            ctx.note(f"vscode: {_tilde(db, home)} is not readable; skipped")
            continue
        info["files"].append(str(db))
        try:
            entries = _vscdb_recents(sqlite3, db)
        except (sqlite3.Error, ValueError, UnicodeError) as e:
            ctx.warn(f"vscode: could not read recents ({_first_line(str(e))})")
            continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            ws = e.get("workspace")
            uris = [e.get("folderUri"), e.get("fileUri"), ws.get("configPath") if isinstance(ws, dict) else None]
            uris = [u for u in uris if isinstance(u, str)]
            if any(u.startswith("vscode-remote:") for u in uris):
                info["remote_entries"] += 1
                continue
            folder = e.get("folderUri")
            if not isinstance(folder, str):
                continue
            sp = urlsplit(folder)
            if sp.scheme != "file" or sp.netloc not in ("", "localhost"):
                continue
            info["entries"] += 1
            paths.append(Path(unquote(sp.path)))
    return info, paths


def _jetbrains(home: Path, ctx: _Ctx) -> Tuple[dict, List[Path]]:
    info = {"files": [], "entries": 0}
    paths: List[Path] = []
    xmls: List[Path] = []
    for base in (home / ".config/JetBrains", home / "Library/Application Support/JetBrains"):
        if base.is_dir():
            xmls += sorted(base.glob("*/options/recentProjects.xml"))
    if not xmls:
        ctx.note("jetbrains: recentProjects.xml not found")
        return info, paths
    import xml.etree.ElementTree as ET
    seen = set()
    for f in xmls:
        info["files"].append(str(f))
        try:
            tree = ET.parse(str(f))
        except (ET.ParseError, OSError) as e:
            ctx.warn(f"jetbrains: could not read {_tilde(f, home)} ({_first_line(str(e))})")
            continue
        found = [el.get("key") for el in tree.iter("entry")]
        for opt in tree.iter("option"):
            if opt.get("name") == "recentPaths":
                found += [sub.get("value") for sub in opt.iter("option") if sub is not opt]
        for raw in found:
            if not isinstance(raw, str) or not raw.startswith(("$USER_HOME$", "/")):
                continue
            p = os.path.normpath(raw.replace("$USER_HOME$", str(home), 1))
            if p not in seen:
                seen.add(p)
                paths.append(Path(p))
    info["entries"] = len(paths)
    return info, paths


def _ssh_words(value: str) -> List[str]:
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def _ssh(home: Path, ctx: _Ctx) -> Tuple[dict, List[dict]]:
    """Host entries of ~/.ssh/config, its Include files (depth 1) and ~/.ssh/config.d/*; the gitpro
    block is skipped. Only Host, HostName, User, Port, IdentityFile and Include are looked at."""
    sshdir = home / ".ssh"
    read: List[Path] = []
    by_alias: Dict[str, dict] = {}

    def glob_ssh(pattern: str) -> List[Path]:
        import glob
        p = os.path.expanduser(pattern) if pattern.startswith("~") else pattern
        if pattern.startswith("~/"):
            p = str(home) + pattern[1:]
        if not os.path.isabs(p):
            p = str(sshdir / p)
        return [Path(x) for x in sorted(glob.glob(p)) if os.path.isfile(x)]

    def parse(path: Path, top: bool) -> None:
        if path in read or _not_ssh_config(path):
            return
        try:
            if not path.is_file() or path.stat().st_size > 1_000_000:
                return
            with open(path, "rb") as f:
                head = f.read(64)
                if _KEY_HEAD.match(head):      # a key after all: stop at its first line
                    ctx.note(f"ssh: {_tilde(path, home)} looks like a key; not read")
                    return
                text = (head + f.read()).decode("utf-8", "replace")
        except OSError:
            return
        read.append(path)
        current: Optional[List[dict]] = None
        managed = False
        for raw in text.splitlines():
            line = raw.strip()
            m = _BLOCK_MARK.match(line)
            if m:
                managed = m[1] == "BEGIN"
                current = None
                continue
            if managed or not line or line.startswith("#"):
                continue
            m = re.match(r"^(\S+?)(?:\s*=\s*|\s+)(.*)$", line)
            if not m:
                continue
            key, value = m[1].lower(), m[2].strip()
            if key == "include":
                if top:
                    for pat in _ssh_words(value):
                        for inc in glob_ssh(pat):
                            parse(inc, False)
                continue
            if key == "match":
                current = None
            elif key == "host":
                current = []
                for pat in _ssh_words(value):
                    if any(c in pat for c in "*?!") or _CONTROL.search(pat):
                        continue
                    e = by_alias.setdefault(pat.lower(), {"alias": pat, "file": str(path)})
                    current.append(e)
            elif current and key in ("hostname", "user", "port", "identityfile"):
                words = _ssh_words(value)
                if words:
                    for e in current:
                        e.setdefault(key, words[0])   # ssh: the first value obtained wins

    parse(sshdir / "config", True)
    if (sshdir / "config.d").is_dir():
        for p in sorted((sshdir / "config.d").iterdir()):
            parse(p, False)
    if not read:
        ctx.note("ssh: ~/.ssh/config not found")
    entries = []
    for e in by_alias.values():
        hn = e.get("hostname")
        if not hn or "%" in hn or hn.lower() == e["alias"].lower() or not HOST_RE.match(hn):
            continue
        port = e.get("port")
        entry = {
            "alias": e["alias"], "hostname": hn, "user": e.get("user"),
            "port": int(port) if port and port.isdigit() and 0 < int(port) < 65536 else None,
            "key": e.get("identityfile"), "file": e["file"], "pub_email": None, "same_forge": False}
        alias, hn_l = e["alias"].lower(), hn.lower()
        if _is_forge(alias) or hn_l in SAME_FORGE:
            # `Host github.com / HostName ssh.github.com / Port 443`: the forge itself reached another
            # way, not an identity alias. Remotes keep (or get) the forge's host; no ssh_alias/ssh_port.
            ctx.note(f"ssh  {_c(e['alias'])} → {hn}: the forge itself (another port or address); not an alias")
            if _is_forge(alias):
                continue
            entry.update(hostname=SAME_FORGE[hn_l], same_forge=True)
        else:
            entry["pub_email"] = _pub_email(e.get("identityfile"), home)
        entries.append(entry)
    return {"files": [str(p) for p in read], "aliases": 0}, entries


def _not_ssh_config(path: Path) -> bool:
    """Files an `Include ~/.ssh/*` or config.d may name that are keys or host lists, never configs."""
    name = path.name
    return (name.startswith("id_") or name.endswith((".pub", ".pem", ".key", ".ppk", ".p12", ".pfx"))
            or name.startswith(("known_hosts", "authorized_keys")) or path.with_name(name + ".pub").exists())


_KEY_HEAD = re.compile(rb"^\s*(-----BEGIN|PuTTY-User-Key-File|openssh-key-v1)")
SAME_FORGE = {"ssh.github.com": "github.com", "altssh.gitlab.com": "gitlab.com"}


def _pub_email(key: Optional[str], home: Path) -> Optional[str]:
    """The email in the comment of <IdentityFile>.pub (never the private key itself)."""
    if not key or "%" in key or _CONTROL.search(key):
        return None
    p = str(home) + key[1:] if key.startswith("~/") else key
    priv = Path(p) if os.path.isabs(p) else home / p
    pub = priv.with_name(priv.name + ".pub")
    try:
        if not pub.is_file() or pub.stat().st_size > 16384:
            return None
        words = pub.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0].split()
    except OSError:
        return None
    for w in words[2:]:
        if _usable_email(w):
            return w
    return None


def _git(*args: str, cwd: Path) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(["git", *args], cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=TIMEOUT, env=_env())
    except (OSError, subprocess.SubprocessError):
        return None


def _gitdir_root(pattern: str, home: Path, origin: Optional[Path]) -> Optional[str]:
    if pattern.startswith("~/"):
        pattern = str(home) + pattern[1:]
    elif pattern.startswith("./") and origin is not None:
        pattern = str(origin.parent) + pattern[1:]
    elif not pattern.startswith("/"):
        return None          # "**/x": anywhere
    m = _GLOB.search(pattern)
    root = pattern.rstrip("/") if m is None else pattern[:m.start()].rsplit("/", 1)[0]
    root = os.path.normpath(root) if root else ""
    return root if root not in ("", "/") and not _CONTROL.search(root) else None


def _pattern_owner(pattern: str) -> Tuple[Optional[str], Optional[str]]:
    """(host, owner) of a hasconfig:remote.*.url: pattern such as git@gitlab.com:grp/**."""
    from .resolve import parse_url
    host, owner, repo = parse_url(pattern)
    if not host or not HOST_RE.match(host):
        return None, None
    segs = (owner.split("/") if owner else []) + ([repo] if repo else [])
    lead = []
    for s in segs:
        if _GLOB.search(s):
            break
        lead.append(s)
    if len(lead) == len(segs):
        lead = lead[:-1]
    owner = "/".join(lead) or None
    return host.lower(), owner


HASCONFIG = "hasconfig:remote.*.url:"


def _redact_pattern(pattern: str) -> Optional[str]:
    """A hasconfig URL pattern without its userinfo (an scp user that is a plain name such as git is
    kept); None when it looks like it holds a token."""
    if _TOKEN_RE.search(pattern):
        return None
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*://)([^/]*)(.*)$", pattern, re.S)
    if m:
        out = m[1] + m[2].rpartition("@")[2] + m[3]
    else:
        authority = pattern.split("/", 1)[0]
        at = authority.rfind("@")
        user = authority[:at]
        out = pattern if at < 0 else (f"{user}@" if ID_RE.match(user) else "") + pattern[at + 1:]
    return None if _TOKEN_RE.search(out) else _c(out)


def _includeif(home: Path, ctx: _Ctx) -> List[dict]:
    if not home.is_dir():
        ctx.note("includeif: no home directory; skipped")
        return []
    r = _git("config", "--global", "-z", "--show-origin", "--get-regexp", r"^includeif\.", cwd=home)
    if r is None:
        ctx.note("includeif: could not run git; skipped")
        return []
    if r.returncode not in (0, 1):
        ctx.warn(f"includeif: could not read the global gitconfig ({_first_line(r.stderr)})")
        return []
    rules = []
    toks = r.stdout.split("\0")
    for origin, entry in zip(toks[0::2], toks[1::2]):
        key, _, value = entry.partition("\n")
        if not key.endswith(".path") or _TOKEN_RE.search(key):
            continue
        cond = key[len("includeif."):-len(".path")]
        if cond.startswith(HASCONFIG):
            pattern = _redact_pattern(cond[len(HASCONFIG):])
            if pattern is None:
                ctx.note("includeif: a hasconfig rule whose URL looks like it holds a secret; skipped")
                continue
            cond = HASCONFIG + pattern
        ofile = Path(origin[5:]) if origin.startswith("file:") else None
        value = value.strip()
        if value.startswith("~/"):
            inc: Optional[Path] = home / value[2:]
        elif os.path.isabs(value):
            inc = Path(value)
        elif ofile is not None and value:
            inc = ofile.parent / value
        else:
            inc = None
        rule = {"condition": _CONTROL.sub("?", cond), "kind": None, "root": None, "host": None, "owner": None,
                "file": str(inc) if inc else None, "name": None, "email": None}
        if cond.startswith(("gitdir:", "gitdir/i:")):
            rule["kind"] = "gitdir"
            rule["root"] = _gitdir_root(cond.split(":", 1)[1], home, ofile)
        elif cond.startswith(HASCONFIG):
            rule["kind"] = "hasconfig"
            rule["host"], rule["owner"] = _pattern_owner(cond[len(HASCONFIG):])
        else:
            continue
        if inc is not None and inc.is_file():
            try:
                head = inc.read_text(encoding="utf-8", errors="replace")[:4096]
            except OSError:
                head = ""
            if files.is_generated(head):
                ctx.note(f"includeif  {rule['condition']} → {_tilde(inc, home)} (written by gitpro; skipped)")
                continue
            try:
                ctx.include_files.add(str(inc.resolve()))
            except OSError:
                pass
            for k in ("name", "email"):
                g = _git("config", "-f", str(inc), "--get", f"user.{k}", cwd=home)
                if g is not None and g.returncode == 0 and g.stdout.strip():
                    rule[k] = g.stdout.strip()
        who = " ".join(x for x in (rule["name"], f"<{rule['email']}>" if rule["email"] else None) if x)
        ctx.note(f"includeif  {rule['condition']} → {_tilde(inc, home) if inc else '?'}" + (f"  ({who})" if who else ""))
        rules.append(rule)
    if not rules:
        ctx.note("includeif: no includeIf rules in the global gitconfig")
    return rules


# ---------------------------------------------------------------- the existing config

def _expand(r: str, home: Path) -> str:
    if r == "~":
        return str(home)
    return os.path.normpath(str(home) + r[1:] if r.startswith("~/") else r)


def _load_config(ctx: _Ctx, explicit: Optional[Path], find: bool, home: Path):
    info = {"path": None, "loaded": False, "ids": [], "emails": [], "scan_roots": None, "exclude": [], "aliases": []}
    if not find and explicit is None:
        return info, None
    try:
        path, how = config.find(explicit, home)
    except config.ConfigError:
        return info, None
    info["path"] = str(path)
    try:
        raw = config._read(path)
    except config.ConfigError as e:
        ctx.warn(f"{e}; its identities and [scan] roots are ignored")
        return info, None
    try:
        sc = config.load_scan(path)
        if isinstance(raw.get("scan"), dict) and "roots" in raw["scan"]:
            info["scan_roots"] = list(sc.roots)
        info["exclude"] = list(sc.exclude)
    except config.ConfigError as e:
        ctx.warn(f"{e}; its [scan] roots are ignored")
    try:
        cfg = config.load_all(path, how)
    except config.ConfigError as e:
        ctx.warn(f"{e}; its identities are ignored")
        return info, None
    info.update(loaded=True, ids=[i.id for i in cfg.identities],
                emails=sorted({i.email.lower() for i in cfg.identities if i.email}),
                aliases=[i.ssh_alias for i in cfg.identities if i.ssh_alias] + list(cfg.default.ssh_hosts))
    return info, cfg


def _config_id(cfg, host: str, owner: str) -> Optional[str]:
    if cfg is None:
        return None
    from .resolve import match_url
    for url in (f"git@{host}:{owner}/x.git", f"https://{host}/{owner}/x.git", f"ssh://git@{host}/{owner}/x.git"):
        ident, _ = match_url(url, cfg)
        if ident is not None:
            return ident.id
    return None


# ---------------------------------------------------------------- collect

def _collapse(paths) -> List[str]:
    out: List[str] = []
    for p in sorted(set(paths), key=lambda s: (s.rstrip("/").count("/"), s)):
        if not any(_under(p, q) for q in out):
            out.append(p)
    return sorted(out)


def collect(sources, *, home: Optional[Path] = None,
            config_path: Optional[Path] = None, find_config: bool = True,
            roots: Optional[List[Path]] = None, reflog: bool = False, budget: float = BUDGET) -> dict:
    """Read the sources and join them into sources, hosts, aliases, roots, rules, config, warnings and
    findings (what each source saw). roots: look for repos under exactly these (editor folders only when under
    one of them), at any depth, for up to `budget` seconds; reflog: a repo whose name and email are not
    set in it gets the identity of the commits made in it (setup, spec 22 §5.3)."""
    home = Path(home) if home else Path.home()
    sources = [s for s in SOURCES if s in sources]
    ctx = _Ctx(home)
    ctx.reflog = reflog
    only = [os.path.normpath(str(r)) for r in roots] if roots is not None else None
    cfg_info, cfg = _load_config(ctx, config_path, find_config, home)
    srcs: Dict[str, Optional[dict]] = {s: None for s in SOURCES}

    ssh_entries: List[dict] = []
    if "ssh" in sources:
        srcs["ssh"], ssh_entries = _ssh(home, ctx)
        ctx.ssh_map = {e["alias"].lower(): e for e in ssh_entries}
    rules: List[dict] = []
    if "includeif" in sources:
        rules = _includeif(home, ctx)
        srcs["includeif"] = {"rules": len(rules)}
        for r in rules:
            if r["root"]:
                ctx.add_root(r["root"])
    editor: List[Tuple[str, Path]] = []
    if "vscode" in sources:
        srcs["vscode"], paths = _vscode(home, ctx)
        editor += [("vscode", p) for p in paths]
    if "jetbrains" in sources:
        srcs["jetbrains"], paths = _jetbrains(home, ctx)
        editor += [("jetbrains", p) for p in paths]
    for src, p in editor:
        if only is not None and not any(_under(os.path.normpath(str(p)), r) for r in only):
            continue
        try:
            is_repo = (p / ".git").exists()
        except OSError:
            is_repo = False
        if is_repo:
            ctx.add_repo(src, p)
            ctx.add_root(p.parent)

    cfg_roots = [_expand(r, home) for r in (cfg_info["scan_roots"] or [])]
    if "repos" in sources:
        from . import scan
        walk = [r for r in _collapse(ctx.roots + cfg_roots) if os.path.isdir(r)]
        exclude = list(cfg_info["exclude"])
        depth: Optional[int] = MAX_DEPTH
        if only is not None:
            walk, depth = [r for r in _collapse(only) if os.path.isdir(r)], None
            if str(home) in walk:
                exclude += HOME_SKIP
        elif not walk and cfg_info["scan_roots"] is None and home.is_dir():
            # nothing else says where repos live: look under ~ (hidden dirs and node_modules are
            # skipped by scan.find; these caches too)
            walk = [str(home)]
            exclude += HOME_SKIP
            ctx.note(f"repos: no roots found; looked under ~ (depth {MAX_DEPTH})")
        deadline = time.monotonic() + budget     # for the walk, then again for reading what it found
        found = scan.find([Path(r) for r in walk], exclude=exclude, max_depth=depth, deadline=deadline)
        srcs["repos"] = {"roots": walk, "count": len(found)}
        if time.monotonic() > deadline:
            ctx.warn(f"repos: stopped looking after {budget:g} s; reading the {len(found)} found by then")
        deadline = time.monotonic() + budget
        for n, p in enumerate(found):
            if time.monotonic() > deadline:
                ctx.warn(f"repos: stopped after {budget:g} s ({n} of {len(found)} repos looked at)")
                break
            ctx.add_repo("repos", p)

    d = _join(ctx, rules, ssh_entries, cfg, cfg_info, cfg_roots)
    d["sources"] = srcs
    if srcs["ssh"] is not None:
        srcs["ssh"]["aliases"] = len(d["aliases"])
    d["home"] = str(home)
    if reflog:
        d["committed"] = ctx.committed
    return d


def _join(ctx: _Ctx, rules, ssh_entries, cfg, cfg_info, cfg_roots) -> dict:
    for r in rules:
        if r["kind"] == "hasconfig" and r["host"] and r["owner"]:
            rec = ctx.rec(r["host"], r["owner"])
            rec["rule"] = rec["rule"] or r
    for rec in ctx.owners.values():
        if rec["rule"] is None:
            rec["rule"] = next((r for r in rules if r["kind"] == "gitdir" and r["root"]
                                and any(_under(p, r["root"]) for p in rec["paths"])), None)
    seen = {h for h, _ in ctx.owners}
    def shown(key, rec) -> str:
        return rec["spellings"].most_common(1)[0][0] if rec["spellings"] else key[1]

    aliases = []
    for e in sorted(ssh_entries, key=lambda e: e["alias"]):
        hn = e["hostname"].lower()
        if not e["same_forge"] and (_is_forge(hn) or hn in seen):
            aliases.append({"alias": e["alias"], "host": hn, "user": e["user"], "port": e["port"], "key": e["key"],
                            "file": e["file"], "pub_email": e["pub_email"],
                            "used_by": sorted(shown(k, rec) for k, rec in ctx.owners.items()
                                              if rec["aliases"].get(e["alias"]))})
            ctx.note(f"ssh  {e['alias']} → {hn}" + (f"  key {e['key']}" if e["key"] else "")
                     + f"  ({_tilde(e['file'], ctx.home)})")

    by_host: Dict[str, List[dict]] = {}
    for k, rec in ctx.owners.items():
        h, o = k[0], shown(k, rec)
        cid = _config_id(cfg, h, o)
        r = rec["rule"]
        by_host.setdefault(h, []).append({
            "owner": o, "repos": len(rec["repos"]), "emails": dict(rec["emails"].most_common()),
            "names": dict(rec["names"].most_common()), "in_config": cid is not None, "config_id": cid,
            "aliases": dict(rec["aliases"]), "sources": sorted(rec["sources"]),
            "rule": {"condition": r["condition"], "name": r["name"], "email": r["email"]} if r else None,
            **({"people": [[n, e, c] for (n, e), c in rec["people"].most_common()]} if ctx.reflog else {})})
    hosts = [{"host": h, "owners": sorted(os_, key=lambda o: (-o["repos"], o["owner"]))} for h, os_ in by_host.items()]
    hosts.sort(key=lambda h: (-sum(o["repos"] for o in h["owners"]), h["host"]))

    real = list(ctx.repo_paths.values())
    roots = [{"path": r, "repos": sum(1 for p in real if _under(p, r)), "exists": True}
             for r in _collapse(ctx.roots + cfg_roots) if os.path.isdir(r)]
    return {"hosts": hosts, "aliases": aliases, "roots": roots, "rules": rules,
            "config": cfg_info, "warnings": ctx.warnings, "findings": ctx.findings}


def _c(text: str) -> str:
    """text for a comment or the terminal: control characters (and Unicode line breaks) as ?."""
    return _SHOW_CONTROL.sub("?", str(text))


def _new_id(owner: str, host: str, taken: set) -> str:
    """scan.derive_id, but always a valid id (never "-")."""
    from .scan import derive_id
    base = re.sub(r"^[^A-Za-z0-9]+", "", re.sub(r"[^A-Za-z0-9._-]", "-", owner)) or host.split(".")[0] or "id"
    base = base if ID_RE.match(base) else "id"
    return derive_id(base, host, taken)


