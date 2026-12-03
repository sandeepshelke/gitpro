"""Exercise the distributable outside the checkout, using a disposable HOME and operator policy."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def smoke(wheel: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="gitpro-wheel-") as temporary:
        root = Path(temporary).resolve()
        package, home = root / "package", root / "home"
        home.mkdir(mode=0o700)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(package)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and
               k not in ("GITPRO_CONFIG", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}
        env.update(HOME=str(home), PYTHONPATH=str(package), GIT_CONFIG_NOSYSTEM="1")
        imported = subprocess.run([sys.executable, "-c", "import gitpro; print(gitpro.__file__)"],
                                  cwd=root, env=env, capture_output=True, text=True, check=True, timeout=30)
        assert Path(imported.stdout.strip()) == package / "gitpro/__init__.py", \
            "Smoke test imported the checkout instead of the wheel"

        def cli(*args: str, text: str = "", code: int = 0) -> dict:
            result = subprocess.run([sys.executable, "-m", "gitpro", *args], cwd=root, env=env,
                                    input=text, capture_output=True, text=True, timeout=30)
            assert result.returncode == code, (args, result.stdout, result.stderr)
            return json.loads(result.stdout)

        version = cli("--version", "--json")
        assert {"setup", "why", "scan.lost", "pin.remove", "dry-run-defaults.v1"} <= set(version["capabilities"])
        assert not {"run.v1", "doctor", "which.json", "mcp.install"} & set(version["capabilities"])   # 0.5.0
        config = home / ".config/gitpro.toml"
        config.parent.mkdir(mode=0o700)
        config.write_text('[default]\nname = "Fixture"\nemail = "fixture@local.test"\n')
        config.chmod(0o600)
        preview = cli("setup", "-n", "--json", code=1)
        assert preview["command"] == "setup" and not (home / ".gitconfig").exists()
        assert cli("plan", "--json", code=2)["error"] == "gitpro plan was removed in 0.5.0; use: gitpro setup -n"
        assert cli("check", "--json", code=1) == preview                          # alias of setup -n
        written = subprocess.run([sys.executable, "-m", "gitpro", "setup", "-y", "--agent", "none"], cwd=root,
                                 env=env, capture_output=True, text=True, timeout=60)
        assert written.returncode == 0 and (home / ".gitconfig").exists(), (written.stdout, written.stderr)
        assert cli("setup", "-n", "--agent", "none", "--json")["pending"] == []     # nothing left to do: exit 0
        message = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
        tools = {t["name"] for t in cli("mcp", text=message)["result"]["tools"]}
        assert tools == {"why", "setup", "scan", "audit", "env", "report"}, tools
        for module in ("llmpro", "releasepro"):                                    # one wheel, three commands
            shown = subprocess.run([sys.executable, "-m", module, "--version"], cwd=root, env=env,
                                   capture_output=True, text=True, timeout=30)
            assert shown.returncode == 0 and shown.stdout.startswith(module), (module, shown.stdout, shown.stderr)
        print(f"Wheel {version['version']}: setup preview/write, tombstone, alias, MCP tools and the "
              "llmpro/releasepro modules passed.")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python tests/smoke_wheel.py PATH.whl")
    smoke(Path(sys.argv[1]).resolve())
