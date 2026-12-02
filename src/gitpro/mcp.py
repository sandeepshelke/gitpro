"""`gitpro mcp`: the read-only MCP server.

The server speaks newline-delimited JSON-RPC 2.0 on stdin/stdout, by hand with the stdlib. Every tool
runs with stdout redirected to stderr, so a stray print never corrupts the stream; responses go to the
saved stdout handle. No tool changes anything or returns credential values.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import inspect
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, Dict, IO, List, Optional, Tuple

from . import __version__, commitcheck
from .config import ConfigError

PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")  # newest last
STRUCTURED_SINCE = "2025-06-18"   # structuredContent only for clients at this version or newer
MAX_ROOTS = 20
CLI_TIMEOUT = 30                  # seconds for `claude mcp add|remove`

INSTRUCTIONS = ("gitpro's tools are read-only: they tell you which git identity (name, email, SSH key, forge "
                "account) a repository uses, why, and whether a commit would be blocked by gitpro's guard. They "
                "never change anything. To change something, show the user the fix command a tool returns and "
                "let them run it.")
ANNOTATIONS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

PARSE_ERROR, INVALID_REQUEST, NO_METHOD, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class ToolError(Exception):
    """A gitpro error a tool reports as a result with isError (the server carries on). data, when given, is
    the same error object the command's --json prints; the result carries it instead of the message."""

    def __init__(self, message: str = "", data: Optional[dict] = None):
        super().__init__(message)
        self.data = data


class RpcError(Exception):
    """A JSON-RPC error response."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------- tool helpers

class Ctx:
    """What a tool gets besides its arguments: -c and the config, loaded on first use (per tools/call)."""

    def __init__(self, cfg_path: Optional[Path] = None):
        self.cfg_path = Path(cfg_path) if cfg_path else None
        self.home = Path.home().resolve()
        self._cfg = None

    def config(self):
        """The config; ConfigError when there is none or it is invalid."""
        from . import config
        if self._cfg is None:
            path, how = config.find(self.cfg_path, self.home)
            self._cfg = config.load_all(path, how)
        return self._cfg

def _absolute(raw: str) -> Path:
    p = Path(raw).expanduser()
    return (p if p.is_absolute() else Path.cwd() / p).resolve()


def _readable_dir(p: Path) -> bool:
    return p.is_dir() and os.access(p, os.R_OK | os.X_OK)


def _dir(raw: str) -> Path:
    """A client path that must be a directory the user can read."""
    p = _absolute(raw)
    if not _readable_dir(p):
        raise ToolError(f"{raw}: not a directory")
    return p


def _repo(raw: str) -> Path:
    """A client path that must be (inside) a git repository."""
    from . import resolve
    p = _absolute(raw)
    if not _readable_dir(p) or resolve.is_repo(p) is None:
        raise ToolError(f"{raw}: not a git repository")
    return p


def _envelope(command: str, obj: dict) -> dict:
    """{"ok", "command", **obj}; an "ok" inside obj wins (as jsonout.emit)."""
    out = {"ok": obj.get("ok", True), "command": command}
    out.update((k, v) for k, v in obj.items() if k not in ("ok", "command"))
    return out


def _cli(command: str, argv: List[str], cfg_path: Optional[Path] = None) -> dict:
    """Run `gitpro <command> <argv>` in-process (the parser is built per call, so extensions and the
    current HOME apply) and return its --json object. An error object becomes a ToolError."""
    from . import cli
    from .args import guarded
    parser, subs = cli.build_parser()
    if cfg_path and "-c" in subs[command]._option_string_actions:
        argv = ["-c", str(cfg_path), *argv]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            args = parser.parse_args([command, *argv])
            rc = guarded(args.func, args)
        except SystemExit as e:
            raise ToolError(f"gitpro {command}: invalid arguments (exit {e.code})") from None
    text = buf.getvalue()
    if not text.strip():
        raise ToolError(f"gitpro {command} printed nothing (exit {rc})")
    obj = json.loads(text)
    if obj.get("ok") is False and obj.get("error"):
        raise ToolError(str(obj["error"]))
    return obj


# ---------------------------------------------------------------- tools

def tool_why(args: dict, ctx: Ctx) -> dict:
    from . import resolve
    resolve.require_git()
    repo = _repo(args["path"])
    try:
        cfg = ctx.config()
    except ConfigError as e:
        if ctx.cfg_path:      # an explicit config is an error, as `why -c PATH --json`
            raise
        # the object `why --json` prints when there is no usable config (shared construction)
        raise ToolError(str(e), _envelope("why", {"ok": False, **resolve.why_error(e, repo)})) from None
    rep = resolve.compare(repo, cfg, remote=args.get("remote"), home=ctx.home)
    data = rep.to_json()
    data.pop("ok")
    from . import cli
    commit = commitcheck.judge(rep, cfg, committer_email=args.get("committer_email"),
                               author_email=args.get("author_email"), message=args.get("message"))
    return {"ok": rep.ok(), "command": "why", "repo": data.pop("repo"),
            "config": {"path": str(cfg.path), "how": cfg.how}, **data,
            "settings": cli.which_data(rep.repo)["settings"], "commit": commit}


def _capped(values) -> List[str]:
    values = list(values or ())
    if len(values) > MAX_ROOTS:
        raise RpcError(INVALID_PARAMS, f"at most {MAX_ROOTS} entries")
    return values


def tool_scan(args: dict, ctx: Ctx) -> dict:
    roots = [str(_dir(r)) for r in _capped(args.get("roots"))]
    argv = ["--json"]
    if args.get("lost"):
        argv.append("--lost")
    for r in _capped(args.get("repos")):
        argv += ["--repo", str(_dir(r))]
    if roots:
        argv += ["--", *roots]
    return _cli("scan", argv, ctx.cfg_path)


def tool_setup(args: dict, ctx: Ctx) -> dict:
    """`gitpro setup -n --json`: ok=false (exit 1) just means something is pending, so it is returned as is."""
    return _cli("setup", ["-n", "--json"], ctx.cfg_path)


def tool_env(args: dict, ctx: Ctx) -> dict:
    repo = _repo(args["path"])
    return _cli("env", ["--json", "--shell", args.get("shell", "sh"), "--", str(repo)], ctx.cfg_path)


_call_spec = commitcheck.call_spec
GUARD_CODES = commitcheck.GUARD_CODES


def tool_audit(args: dict, ctx: Ctx) -> dict:
    from . import audit  # type: ignore[attr-defined]
    repo = _repo(args["path"])
    rng = args.get("range")
    if rng is not None and rng.startswith("-"):
        raise ToolError("range must not start with '-'")
    # 08 §11: audit.collect(repo, cfg, range, all) -> dict
    rep = _call_spec(audit.collect, [("repo", repo), ("cfg", ctx.config()), ("range", rng),
                                     ("all", bool(args.get("all")))])
    return _envelope("audit", rep)


def tool_report(args: dict, ctx: Ctx) -> dict:
    """A redacted bug report and its prefilled issue url; nothing is sent, opened or recorded."""
    from . import report
    kind = args.get("kind", "bug")
    repo = _repo(args["path"]) if "path" in args else None
    try:
        d = report.build_draft(kind, message=args.get("message"), repo=repo, config=ctx.cfg_path)
    except report.ReportError as e:
        raise ToolError(str(e)) from None
    if d.hits:
        kinds = ", ".join(dict.fromkeys(h["kind"] for h in d.hits))
        where = ", ".join(dict.fromkeys(h["section"] for h in d.hits))
        raise ToolError(f"no draft: it would contain {kinds} in {where}; nothing was shown or sent")
    return {"ok": True, "command": "report", "title": d.title, "body": d.body, "url": d.url,
            "security_url": report.ADVISORY_URL, "truncated": d.truncated}


# ---------------------------------------------------------------- the registry

def _schema(props: dict, required: Tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


def _string(desc: str, **extra) -> dict:
    return {"type": "string", "minLength": 1, "description": desc, **extra}


def _strings(desc: str, **items) -> dict:
    return {"type": "array", "items": {"type": "string", "minLength": 1, **items}, "maxItems": MAX_ROOTS,
            "description": desc}


COMMIT_PROPS = {"author_email": _string("the commit's author email (default: the committer)"),
                "committer_email": _string("the committer email (default: what git would use in the repo)"),
                "message": {"type": "string", "description": "the commit message, for the Co-Authored-By rules"}}
PATH = _string("a directory inside the git repository (absolute, or relative to the server's directory)")


class Tool:
    """One MCP tool; `fn(args, ctx) -> dict` is looked up per call, so tests can replace it."""

    def __init__(self, name: str, description: str, schema: dict, fn: Callable[[dict, Ctx], dict],
                 module: Optional[str] = None):
        self.name, self.description, self.schema, self.fn, self.module = name, description, schema, fn, module

    def available(self) -> bool:
        """False when the module behind the tool is not installed (or blocked with sys.modules[...] = None)."""
        if self.module is None:
            return True
        try:
            importlib.import_module(self.module)
        except ImportError:
            return False
        return True

    def listing(self) -> dict:
        return {"name": self.name, "description": self.description, "inputSchema": self.schema,
                "annotations": ANNOTATIONS}


TOOLS: Dict[str, Tool] = {t.name: t for t in (
    Tool("why", "Which gitpro identity a repo should use, which it really uses, why, and the fix command for "
         "every problem; same as `gitpro why --json`. Also gives the repo's git settings (`settings`) and answers "
         "\"would the guard block this commit?\" (`commit`; pass committer_email, author_email and message to "
         "judge a particular commit).",
         _schema({"path": PATH, "remote": _string("judge against this remote (name or url) instead of origin"),
                  **COMMIT_PROPS}, ("path",)), tool_why),
    Tool("scan", "List repositories under the given roots (or only the given repos) and the identity git uses "
         "in each; never fixes anything. Same as `gitpro scan --json`; lost=true adds the `lost` member "
         "(unpushed branches, stashes, dirty trees and so on, as `gitpro scan --lost`).",
         _schema({"roots": _strings("directories to search (default: the configured roots)"),
                  "lost": {"type": "boolean", "description": "also report work that exists only here (--lost)"},
                  "repos": _strings("only these repositories, not the repos under them")}), tool_scan),
    Tool("env", "Shell lines that set GH_TOKEN etc. for the repo's identity: the commands that fetch the "
         "tokens, never their values. Same as `gitpro env --json`.",
         _schema({"path": PATH, "shell": {"type": "string", "enum": ["sh", "fish", "pwsh"],
                                          "description": "shell syntax (default: sh)"}}, ("path",)),
         tool_env, "gitpro.envcmd"),
    Tool("setup", "What `gitpro setup` would do, without doing it (`setup -n --json`): the identities, what is "
         "already set up and what is pending. ok=false means something is pending, not an error. Never changes "
         "anything; show the user `gitpro setup` to run.", _schema({}), tool_setup),
    Tool("audit", "Commits whose author or committer is not the repo's identity, and agent trailers; never "
         "rewrites. Same as `gitpro audit --json`.",
         _schema({"path": PATH, "range": _string("a git revision range (default: the unpushed commits)"),
                  "all": {"type": "boolean", "description": "every commit on the branch"}}, ("path",)),
         tool_audit, "gitpro.audit"),
    Tool("report", "Draft a redacted gitpro bug report (versions, a redacted why, the last crash or "
         "denial) and the prefilled GitHub issue URL. It never sends or opens anything. Show the user the draft "
         "and the URL and let them decide; for a security problem, give them security_url instead of an issue.",
         _schema({"path": PATH, "kind": {"type": "string", "enum": ["bug", "crash", "denial"],
                                         "description": "what to report (default: bug)"},
                  "message": {"type": "string", "minLength": 1, "maxLength": 2000,
                              "description": "what happened (redacted before it is used)"}}),
         tool_report),
)}


def _check_value(name: str, spec: dict, value: object) -> None:
    kind = spec["type"]
    if kind == "string":
        good = isinstance(value, str) and "\0" not in value and len(value) >= spec.get("minLength", 0)
    elif kind == "boolean":
        good = isinstance(value, bool)
    elif kind == "integer":
        good = type(value) is int
    elif kind == "object":
        good = isinstance(value, dict)
        if good:
            validate(spec, value)
    elif kind == "array":
        if isinstance(value, list) and len(value) > spec.get("maxItems", len(value)):
            raise RpcError(INVALID_PARAMS, f"'{name}': at most {spec['maxItems']} entries")
        good = isinstance(value, list)
        for v in value if good else ():
            _check_value(name, spec["items"], v)
    else:
        good = False
    if not good:
        article = "an" if kind[0] in "aeiou" else "a"
        raise RpcError(INVALID_PARAMS, f"'{name}' must be {article} {kind}"
                       + (" (non-empty)" if kind == "string" else ""))
    if kind == "string" and len(value) > spec.get("maxLength", len(value)):
        raise RpcError(INVALID_PARAMS, f"'{name}' is too long")
    if "enum" in spec and value not in spec["enum"]:
        raise RpcError(INVALID_PARAMS, f"'{name}' must be one of {', '.join(map(str, spec['enum']))}")


def validate(schema: dict, args: object) -> None:
    """The subset of JSON Schema the tools use; RpcError -32602 when args do not fit."""
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "arguments must be an object")
    for key in schema["required"]:
        if key not in args:
            raise RpcError(INVALID_PARAMS, f"missing argument '{key}'")
    for key, value in args.items():
        if key not in schema["properties"]:
            raise RpcError(INVALID_PARAMS, f"unknown argument '{key}'")
        _check_value(key, schema["properties"][key], value)


# ---------------------------------------------------------------- the server

def redact(value: object) -> object:
    """value with a password or token in any URL (userinfo or secret query parameter) replaced by ***
    (resolve.redact_url), in every string and key, however deep: the backstop that keeps credentials in remote URLs from the model."""
    from .resolve import redact_text
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {redact(k): redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def _open_log(path: Path) -> IO[str]:
    fd = os.open(str(Path(path).expanduser()), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    return os.fdopen(fd, "a", encoding="utf-8")


class Server:
    """One client session: the negotiated version, the output handle, the optional log."""

    def __init__(self, out: IO[str], cfg_path: Optional[Path], log: Optional[IO[str]] = None):
        self.out, self.cfg_path, self.log = out, cfg_path, log
        self.version = PROTOCOL_VERSIONS[-1]

    def note(self, arrow: str, text: str) -> None:
        if not self.log:
            return
        try:
            self.log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {arrow} {text.rstrip()}\n")
            self.log.flush()
        except (OSError, ValueError) as e:   # disk full, file gone: the session goes on without the log
            self.log = None
            print(f"⚠ gitpro mcp: --log stopped ({type(e).__name__}: {e})", file=sys.stderr)

    def send(self, msg: dict) -> None:
        text = json.dumps(msg)   # ASCII escapes: the stream never depends on an encoding
        self.note("→", text)
        self.out.write(text + "\n")
        self.out.flush()

    def handle(self, line: str) -> Optional[dict]:
        """The response to one line, or None (notifications, responses sent to us)."""
        self.note("←", line)
        try:
            msg = json.loads(line, object_pairs_hook=_unique_members)
        except DuplicateMember:
            return _error(None, PARSE_ERROR, "parse error: duplicate JSON member")
        except (ValueError, RecursionError):      # RecursionError: nesting deeper than the parser allows
            return _error(None, PARSE_ERROR, "parse error")
        if not isinstance(msg, dict):
            return _error(None, INVALID_REQUEST, "invalid request: not an object")
        method = msg.get("method")
        if not isinstance(method, str) and ("result" in msg or "error" in msg):
            return None                            # a response to a request we never send
        is_request = "id" in msg
        mid = msg.get("id")
        if is_request and (mid is None or isinstance(mid, bool) or not isinstance(mid, (str, int))):
            return _error(None, INVALID_REQUEST, "invalid request: id must be a string or an integer")
        if msg.get("jsonrpc") != "2.0":
            return _error(mid, INVALID_REQUEST, 'invalid request: "jsonrpc" must be "2.0"') if is_request else None
        if not isinstance(method, str):
            return _error(mid, INVALID_REQUEST, "invalid request: no method")
        if not is_request:
            return None
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": self.dispatch(method, msg.get("params"))}
        except RpcError as e:
            return _error(mid, e.code, e.message)

    def dispatch(self, method: str, params: object) -> dict:
        params = {} if params is None else params
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1]
            return {"protocolVersion": self.version, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "gitpro", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [t.listing() for t in TOOLS.values() if t.available()]}
        if method == "tools/call":
            return self.call(params)
        empty = {"resources/list": "resources", "resources/templates/list": "resourceTemplates",
                 "prompts/list": "prompts"}
        if method in empty:
            return {empty[method]: []}
        raise RpcError(NO_METHOD, f"method not found: {method}")

    def call(self, params: dict) -> dict:
        name = params.get("name")
        tool = TOOLS.get(name) if isinstance(name, str) else None
        if tool is None or not tool.available():
            raise RpcError(INVALID_PARAMS, f"unknown tool: {name}")
        args = params.get("arguments")
        args = {} if args is None else args
        validate(tool.schema, args)
        print(f"gitpro mcp: tools/call {tool.name}", file=sys.stderr)   # the tool only, never its arguments
        try:
            with contextlib.redirect_stdout(sys.stderr):
                obj = tool.fn(args, Ctx(self.cfg_path))
            return self.result(obj)
        except RpcError:
            raise
        except (SystemExit, KeyboardInterrupt) as e:   # one request never ends the session
            code = getattr(e, "code", None)
            return self.failed(f"internal error: the tool stopped ({type(e).__name__}"
                               + (f" {code}" if code not in (None, 0) else "") + ")")
        except (ToolError, ConfigError, OSError, UnicodeError) as e:
            return self.failed_with(str(e), getattr(e, "data", None))
        except subprocess.CalledProcessError as e:
            cmd = e.cmd if isinstance(e.cmd, str) else shlex.join(str(c) for c in e.cmd)
            return self.failed(f"{cmd} failed ({e.returncode})")
        except Exception as e:  # noqa: BLE001 - a tool must never kill the server
            tb = traceback.format_exc()
            sys.stderr.write(tb)
            self.note("!", tb)
            try:
                from . import incident
                incident.record_crash(f"mcp {tool.name}", e)
            except Exception:  # noqa: BLE001 - recording never changes the answer
                pass
            return self.failed(f"internal error: {type(e).__name__}")

    def result(self, obj: dict) -> dict:
        """The tools/call result; TypeError/ValueError when obj is not plain JSON (call() makes that isError)."""
        if not isinstance(obj, dict):
            raise TypeError(f"tool returned {type(obj).__name__}, not an object")
        obj = redact(obj)
        out = {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, allow_nan=False)}],
               "isError": False}
        if self.version >= STRUCTURED_SINCE:
            out["structuredContent"] = obj
        return out

    @staticmethod
    def failed(message: str) -> dict:
        return {"content": [{"type": "text", "text": f"✗ {redact(message)}"}], "isError": True}

    def failed_with(self, message: str, data: Optional[dict]) -> dict:
        """An error result. With data, the command's own error object, as `--json` prints it."""
        if data is None:
            return self.failed(message)
        obj = redact(data)
        out = {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, allow_nan=False)}],
               "isError": True}
        if self.version >= STRUCTURED_SINCE:
            out["structuredContent"] = obj
        return out


class DuplicateMember(ValueError):
    pass


def _unique_members(pairs: list) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise DuplicateMember(key)
        out[key] = value
    return out


def _error(mid: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(stdin: IO[str], stdout: IO[str], cfg_path: Optional[Path] = None, log: Optional[Path] = None) -> int:
    """Answer JSON-RPC lines from stdin on stdout until EOF; returns 0."""
    logf = _open_log(log) if log else None
    old = os.environ.get("GIT_TERMINAL_PROMPT")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    server = Server(stdout, cfg_path, logf)
    try:
        while True:
            line = stdin.readline()
            if not line:
                return 0
            if line.strip():
                try:
                    reply = server.handle(line)
                except Exception as e:  # noqa: BLE001 - one bad request never ends the session
                    sys.stderr.write(traceback.format_exc())
                    reply = _error(None, INTERNAL_ERROR, f"internal error: {type(e).__name__}")
                if reply is not None:
                    server.send(reply)
    finally:
        if old is None:
            os.environ.pop("GIT_TERMINAL_PROMPT", None)
        else:
            os.environ["GIT_TERMINAL_PROMPT"] = old
        if logf:
            logf.close()


def _private_streams() -> Tuple[IO[str], IO[str]]:
    """The protocol streams on private copies of fds 0 and 1. fd 0 becomes /dev/null and fd 1 a copy of
    stderr, so no child process and no stray write can read or corrupt the stream."""
    sys.stdout.flush()
    try:
        rfd, wfd = os.dup(0), os.dup(1)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        os.dup2(2, 1)
    except OSError:
        return sys.stdin, sys.stdout
    return (open(rfd, "r", encoding="utf-8", errors="replace"),
            open(wfd, "w", encoding="utf-8", newline="\n"))


@contextlib.contextmanager
def _termination_signals():
    """Let SIGTERM unwind like Ctrl-C."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def terminate(signum, frame):
        raise KeyboardInterrupt

    old = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, old)


def cmd_mcp(args: argparse.Namespace) -> int:
    stdin, stdout = _private_streams()
    with _termination_signals():
        return serve(stdin, stdout, args.config, args.log)


# ---------------------------------------------------------------- install / uninstall

AGENTS = ("claude", "claude-desktop", "copilot", "cursor", "gemini", "opencode")
ENTRY = {"type": "stdio", "command": "gitpro", "args": ["mcp"]}
PLAIN_ENTRY = {"command": "gitpro", "args": ["mcp"]}               # formats that document no "type"
OPENCODE_ENTRY = {"type": "local", "command": ["gitpro", "mcp"]}
COPILOT_ENTRY = {"type": "local", "command": "gitpro", "args": ["mcp"], "tools": ["*"]}   # "*": all the tools
PROJECT_FILES = {"claude": ".mcp.json", "copilot": ".github/mcp.json", "cursor": ".cursor/mcp.json"}
CLAUDE_ADD = ["claude", "mcp", "add", "--scope", "user", "--transport", "stdio", "gitpro", "--", "gitpro", "mcp"]
CLAUDE_REMOVE = ["claude", "mcp", "remove", "--scope", "user", "gitpro"]


def _user_target(agent: str, home: Path) -> Tuple[Path, str, dict]:
    """(file, servers key, entry) for an agent's user-level config."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    if agent == "claude":
        return home / ".claude.json", "mcpServers", ENTRY
    if agent == "claude-desktop":
        base = home / "Library/Application Support/Claude" if sys.platform == "darwin" else xdg / "Claude"
        return base / "claude_desktop_config.json", "mcpServers", PLAIN_ENTRY
    if agent == "copilot":
        return home / ".copilot/mcp-config.json", "mcpServers", COPILOT_ENTRY
    if agent == "cursor":
        return home / ".cursor/mcp.json", "mcpServers", ENTRY
    if agent == "gemini":
        return home / ".gemini/settings.json", "mcpServers", PLAIN_ENTRY
    return xdg / "opencode/opencode.json", "mcp", OPENCODE_ENTRY


def _target(args: argparse.Namespace) -> Tuple[Path, str, dict]:
    if args.scope == "user":
        return _user_target(args.agent, Path(args.home).expanduser())
    from . import resolve
    rel = PROJECT_FILES.get(args.agent)
    if rel is None:
        raise ConfigError(f"{args.agent} has no project-level config; use --scope user")
    if not args.write and args.yes:
        raise ConfigError(f"{rel} is shared with your team; re-run with --write to edit it (backup + undo), "
                          "or use --scope user")
    top = resolve.is_repo(Path.cwd())
    if top is None:
        raise ConfigError(f"{Path.cwd()}: not a git repository (--scope project edits the repo's {rel})")
    return top / rel, "mcpServers", COPILOT_ENTRY if args.agent == "copilot" else ENTRY


def _ours(value: object, entry: dict) -> bool:
    """True when value is gitpro's own server entry (extra keys such as "env" are allowed)."""
    return isinstance(value, dict) and value.get("command") == entry["command"] and value.get("args") == entry.get("args")


def _precheck(path: Path, key: str, snippet: str) -> Optional[dict]:
    """The file's JSON (None when missing); ConfigError for anything gitpro must not edit."""
    from . import jsonfile, undo
    obj = jsonfile.read_object(path, snippet)
    if obj is not None and not isinstance(obj.get(key, {}), dict):
        raise ConfigError(f"{undo.tilde(path)}: {key} is not an object; fix it by hand (nothing written)")
    return obj


def _foreign(path: Path, current: object) -> str:
    cmd = current.get("command") if isinstance(current, dict) else None
    return f"{_tilde_path(path)} already has a 'gitpro' server that is not gitpro's own" + \
        (f" (command {json.dumps(cmd)})" if cmd is not None else "")


def _tilde_path(path: Path) -> str:
    from . import undo
    return undo.tilde(path)


def _claude_cli(args: argparse.Namespace, removing: bool, confirm: Callable[[str], bool]) -> Optional[dict]:
    """Register/unregister through `claude mcp add|remove` (the CLI owns ~/.claude.json). The outcome, or
    None when the caller should edit the file itself (the CLI failed)."""
    from . import undo, view
    argv, back = (CLAUDE_REMOVE, CLAUDE_ADD) if removing else (CLAUDE_ADD, CLAUDE_REMOVE)
    if not confirm(f"run: {shlex.join(argv)}\n"):
        return {"changed": False, "aborted": True}
    command = "mcp uninstall" if removing else "mcp install"
    script = undo.write(command, [shlex.join(back)], what=f"ran {shlex.join(argv[:3])}")
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=CLI_TIMEOUT)
        rc: object = r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        rc = "timeout" if isinstance(e, subprocess.TimeoutExpired) else type(e).__name__
    if rc == 0:
        return {"changed": True, "backup": None, "undo": script, "via": "claude-cli"}
    script.unlink()
    view.warn(f"{shlex.join(argv[:3])} failed ({rc}); editing ~/.claude.json directly")
    return None


def _file_edit(args, path: Path, key: str, entry: dict, removing: bool, confirm, snippet: str) -> dict:
    from . import jsonfile, view

    def mutate(obj):
        if not isinstance(obj, dict) or not isinstance(obj.get(key, {}), dict):
            raise ConfigError(f"{_tilde_path(path)}: {key} is not an object; fix it by hand (nothing written)")
        servers = obj.setdefault(key, {})
        current = servers.get("gitpro")
        # checked again on the content edit_json re-read: the claude CLI may have written it meanwhile
        if current is not None and not _ours(current, entry) and not getattr(args, "force", False):
            raise ConfigError(_foreign(path, current) + ("; left alone" if removing else
                                                          "; re-run with --force to replace it"))
        if removing:
            servers.pop("gitpro", None)
            if not servers and args.scope == "project":
                del obj[key]            # the team file keeps no empty "mcpServers": {}
        else:
            servers["gitpro"] = entry
        return obj
    if args.agent == "claude" and args.scope == "user":
        # R-036: a running Claude Code rewrites ~/.claude.json constantly
        view.warn("close Claude Code first: it rewrites ~/.claude.json while it runs and could undo this edit")
    res = jsonfile.edit_json(path, mutate, command="mcp uninstall" if removing else "mcp install", jsonc=False,
                             create={}, confirm=confirm, mkdir=True, snippet=snippet)
    return {"changed": res.changed, "aborted": not res.changed, "backup": res.backup, "undo": res.undo,
            "via": "file"}


def _report(args, path: Path, removing: bool, outcome: dict) -> int:
    from . import jsonout, undo, view
    command = "mcp uninstall" if removing else "mcp install"
    if args.json:
        jsonout.emit(command, {"file": str(path), "changed": outcome["changed"],
                               "backup": str(outcome["backup"]) if outcome.get("backup") else None,
                               "undo": str(outcome["undo"]) if outcome.get("undo") else None,
                               "via": outcome.get("via", "file")}, ok=not outcome.get("aborted"))
        return 1 if outcome.get("aborted") else 0
    if outcome.get("aborted"):
        view.aborted()
        return 1
    if not outcome["changed"]:
        view.ok(f"{'not registered' if removing else 'already registered'} in {undo.tilde(path)}, nothing to do")
        return 0
    how = "with claude mcp " + ("remove" if removing else "add") if outcome["via"] == "claude-cli" \
        else f"in {undo.tilde(path)}"
    view.ok(f"{'removed' if removing else 'registered'} the gitpro MCP server {how}")
    restores = (f"restores the whole file from {undo.tilde(outcome['backup'])}; changes made to it later, "
                "e.g. by Claude Code, are lost") if outcome.get("backup") else \
        ("re-registers it" if removing else "removes it")
    print(f"↩ undo: sh {undo.tilde(outcome['undo'])}   ({restores})")
    return 0


def _edit(args: argparse.Namespace, removing: bool) -> int:
    from .args import fail, preview_only, preview_result
    from . import jsonfile, view
    if args.json and not args.yes and not preview_only(args):
        return fail("--json needs -y (there is no confirmation in JSON mode)", args)
    path, key, entry = _target(args)
    if args.agent == "claude" and not removing and not args.json:
        view.step("plugin users already have the server (the gitpro plugin ships .mcp.json)")
    snippet = json.dumps({key: {"gitpro": entry}})
    obj = _precheck(path, key, snippet)
    current = (obj or {}).get(key, {}).get("gitpro")
    if removing and current is not None and not _ours(current, entry):
        view.warn(f"{_foreign(path, current)}; left alone")
        return 1
    if not removing and current is not None and not _ours(current, entry) and not getattr(args, "force", False):
        return fail(f"{_foreign(path, current)}; re-run with --force to replace it", args)
    if (current is None) if removing else _ours(current, entry):
        return _report(args, path, removing, {"changed": False, "via": "file"})
    if preview_only(args):
        if not args.json:
            print(f"Would {'remove' if removing else 'register'} gitpro in {path}:\n{snippet}")
        return preview_result(args, "mcp uninstall" if removing else "mcp install",
                              {"file": str(path), "changed": False, "entry": entry,
                               "action": "remove" if removing else "install", "backup": None, "undo": None})
    confirm = jsonfile.confirm_once(args, "Remove it?" if removing else "Register it?")
    outcome = None
    if args.agent == "claude" and args.scope == "user" and shutil.which("claude"):
        outcome = _claude_cli(args, removing, confirm)
    if outcome is None:
        outcome = _file_edit(args, path, key, entry, removing, confirm, snippet)
    return _report(args, path, removing, outcome)


def install_change(agent: str, home: Path) -> Optional[str]:
    """For gitpro setup: what `mcp install --agent AGENT` would do at user scope, or None when gitpro is
    registered. ConfigError for a file gitpro must not edit or a 'gitpro' entry that is not ours."""
    path, key, entry = _user_target(agent, home)
    obj = _precheck(path, key, json.dumps({key: {"gitpro": entry}}))
    current = (obj or {}).get(key, {}).get("gitpro")
    if _ours(current, entry):
        return None
    if current is not None:
        raise ConfigError(f"{_foreign(path, current)}; left alone (remove that entry, then run "
                          f"gitpro setup --agent {agent})")
    if agent == "claude" and shutil.which("claude"):
        return f"run {shlex.join(CLAUDE_ADD)}"
    return f"{'update' if obj is not None else 'create'} {_tilde_path(path)}"


def cmd_install(args: argparse.Namespace) -> int:
    return _edit(args, removing=False)


def cmd_uninstall(args: argparse.Namespace) -> int:
    return _edit(args, removing=True)


# ---------------------------------------------------------------- CLI

def register(sub, common, confirm) -> None:
    from .args import capability
    p = sub.add_parser("mcp", parents=[common],
                       help="run the read-only MCP server for AI assistants (stdio); gitpro setup --agent NAME registers it")
    p.add_argument("--log", type=Path, metavar="FILE", help="append every request and response to FILE (0600)")
    # the execution tools these opted into were removed in 0.5.0; accepted so old registrations still start
    p.add_argument("--allow-execution", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--approval-policy", type=Path, help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_mcp)
    actions = p.add_subparsers(dest="mcp_action", metavar="ACTION")
    for name, func, text in (("uninstall", cmd_uninstall, "remove the registration (backup + undo)"),):
        a = actions.add_parser(name, parents=[confirm], help=text)
        a.add_argument("--agent", choices=AGENTS, default="claude", help="which assistant (default: claude)")
        a.add_argument("--scope", choices=("user", "project"), default="user",
                       help="user config (default) or the repo's tracked file (claude, copilot, cursor)")
        a.add_argument("--json", action="store_true", help="machine-readable output (needs -y)")
        a.add_argument("--home", type=Path, default=Path.home(), help=argparse.SUPPRESS)
        a.set_defaults(func=func, command=f"mcp {name}")
    capability("mcp")
