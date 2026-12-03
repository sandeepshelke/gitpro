"""Install the llmpro package for PyPI (llmpro/pypi, stamped) as pipx would, next to the gitpro wheel it pins
from the same folder: it must carry no code, pin that gitpro, and give gitpro's commands at its version."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def smoke(wheel: Path) -> None:
    version = wheel.name.split("-")[1]
    gitpro = wheel.with_name(f"gitpro-{version}-py3-none-any.whl")
    assert gitpro.is_file(), f"{gitpro.name} is not next to {wheel.name}"
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        meta = archive.read(next(n for n in names if n.endswith(".dist-info/METADATA"))).decode()
    assert all(".dist-info/" in n for n in names), f"the llmpro package carries code: {names}"
    assert f"Requires-Dist: gitpro=={version}\n" in meta, meta
    assert "<!-- mcp-name: io.github.sandeepshelke/llmpro -->" in meta, "the MCP Registry looks for this line"
    with tempfile.TemporaryDirectory(prefix="llmpro-package-") as temporary:
        root = Path(temporary).resolve()
        venv, home, store = root / "venv", root / "home", root / "store"
        home.mkdir(mode=0o700)
        store.mkdir()
        python = str(venv / "bin/python")
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=120)
        # gitpro's wheel first (its dependencies from the index), then llmpro from this folder only: so the pin
        # is met by the gitpro built here, never by one already on PyPI
        subprocess.run([python, "-m", "pip", "install", "--quiet", str(gitpro)], check=True, timeout=300)
        subprocess.run([python, "-m", "pip", "install", "--quiet", "--no-index", "--find-links", str(wheel.parent),
                        str(wheel)], check=True, timeout=300)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and
               k not in ("AGENTS_STORE", "GITPRO_CONFIG", "XDG_CONFIG_HOME", "PYTHONPATH", "VIRTUAL_ENV")}
        env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
        installed = subprocess.run([python, "-c", "from importlib.metadata import version as v; "
                                    "print(v('llmpro'), v('gitpro'))"],
                                   cwd=root, env=env, capture_output=True, text=True, check=True, timeout=30)
        assert installed.stdout.split() == [version, version], installed.stdout

        def run(command: str, *args: str, text: str = "") -> subprocess.CompletedProcess:
            result = subprocess.run([str(venv / "bin" / command), *args], cwd=root, env=env, input=text,
                                    capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, (command, args, result.stdout, result.stderr)
            return result

        assert run("llmpro", "--version").stdout.strip() == f"llmpro {version}"
        assert json.loads(run("gitpro", "--version", "--json").stdout)["version"] == version
        assert run("releasepro", "--version").stdout.startswith("releasepro ")
        requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        replies = [json.loads(line) for line in run("llmpro", "--store", str(store), "mcp",
                                                    text="".join(json.dumps(r) + "\n" for r in requests)).stdout.splitlines()]
        assert replies[0]["result"]["serverInfo"] == {"name": "llmpro", "version": version}, replies[0]
        assert {"find", "check"} <= {t["name"] for t in replies[1]["result"]["tools"]}, replies[1]
        print(f"llmpro {version}: no code, pins gitpro {version}; llmpro, gitpro, releasepro and the MCP server run.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python tests/smoke_llmpro.py dist/llmpro-X.Y.Z-py3-none-any.whl")
    smoke(Path(sys.argv[1]).resolve())
