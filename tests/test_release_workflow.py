"""release.yml, pages.yml and scripts/versions.py (spec 20, sections 4, 15 and 16). releasepro runs the
release; these tests read the files and touch no network."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_versions_script_prints_the_version_and_refuses_a_bad_one(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import versions
    (tmp_path / "src/gitpro").mkdir(parents=True)
    vfile = tmp_path / "src/gitpro/VERSION"
    with pytest.raises(ValueError, match="src/gitpro/VERSION"):
        versions.version(tmp_path)
    for text, why in (("1.2  note\n", "is not X.Y.Z"), ("\n", "is not X.Y.Z"), ("v1.2.3 x\n", "is not X.Y.Z")):
        vfile.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=why):
            versions.version(tmp_path)
    r = subprocess.run([sys.executable, str(ROOT / "scripts/versions.py")], capture_output=True, text=True)
    first = (ROOT / "src/gitpro/VERSION").read_text(encoding="utf-8").split("\n", 1)[0].split()[0]
    assert r.returncode == 0 and r.stdout.strip() == first


def test_workflows_are_safe_to_run_again():
    """release.yml: an existing tag at this commit or an existing release is kept, another sha stops; PyPI
    skips files it has. pages.yml keeps no git credentials."""
    release_yml = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "python3 scripts/versions.py" in release_yml
    assert "skip-existing: true" in release_yml
    assert "gh release upload" in release_yml and "--clobber" in release_yml
    assert "gh release create" in release_yml and "--verify-tag" in release_yml
    assert 'git/ref/tags/$TAG' in release_yml and '"$sha" = "$GITHUB_SHA"' in release_yml
    pages = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
    assert "persist-credentials: false" in pages


def test_the_site_goes_last_and_mcp_registry_needs_only_pypi():
    """Spec 20 section 15: gitpro.dev is deployed once every channel has the version; a skipped channel
    doesn't hold it back, a failed one does. The MCP Registry checks the package on PyPI, so it waits for
    pypi alone."""
    jobs = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    block = {m.group(1): m.group(2) for m in re.finditer(r"^  ([a-z-]+):\n((?:    .*\n|\n)*)", jobs, re.M)}
    assert "    needs: [pypi, marketplace, openvsx, mcp-registry]\n" in block["site"]
    assert ("    if: ${{ !cancelled() && !failure() && needs.pypi.result == 'success' "
            "&& needs.mcp-registry.result == 'success' }}\n") in block["site"]
    assert "    needs: [check, pypi]\n" in block["mcp-registry"]


def test_the_release_notes_come_from_the_changelog():
    """Spec 20 section 16: check stops a version with no CHANGELOG.md section; the GitHub release gets the
    notes as its body, also on a re-run, and ANNOUNCEMENT.md as an asset; GitHub's generated notes are
    not used. releasepro.toml lists ANNOUNCEMENT.md among the assets that verify checks."""
    jobs = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    block = {m.group(1): m.group(2) for m in re.finditer(r"^  ([a-z-]+):\n((?:    .*\n|\n)*)", jobs, re.M)}
    assert 'releasepro notes --check "$v"' in block["check"]
    assert 'releasepro notes "$VERSION" --write notes' in block["build"]
    assert "--generate-notes" not in jobs
    assert block["github"].count("--notes-file notes/RELEASE_NOTES.md") == 2
    assert block["github"].count("notes/ANNOUNCEMENT.md") == 2
    # releasepro ships in this package (0.5.0): the release runs its own, never one from PyPI
    assert "releasepro==" not in (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert re.findall(r"pip install \S*releasepro\S*", jobs) == []
    assert "- run: pip install .   #" in block["check"]
    assert "pip install dist/gitpro-*.whl" in block["build"]
    toml = (ROOT / "releasepro.toml").read_text(encoding="utf-8")
    assert '"ANNOUNCEMENT.md"' in toml and 'changelog = "CHANGELOG.md"' in toml


def test_the_llmpro_package_is_built_tested_and_published_with_gitpro():
    """0.5.1: llmpro/pypi is built after --stamp (the VS Code step runs it), smoke-tested against the gitpro
    wheel of the same run, attached to the release with it, and uploaded by the same pypi job. The MCP
    Registry job publishes its server.json after gitpro's. The smoke tests name the gitpro wheel, since
    dist/ holds two."""
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    jobs = release.split("\njobs:\n", 1)[1]
    block = {m.group(1): m.group(2) for m in re.finditer(r"^  ([a-z-]+):\n((?:    .*\n|\n)*)", jobs, re.M)}
    build = block["build"]
    assert build.index("versions.py --stamp") < build.index("python -m build --outdir dist llmpro/pypi") \
        < build.index("python tests/smoke_llmpro.py dist/llmpro-*.whl") < build.index("sha256sum")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    for text in (release, ci):
        assert "dist/*.whl\n" not in text.split("upload-artifact")[0]
    assert "python tests/smoke_llmpro.py dist/llmpro-*.whl" in ci
    assert "rm dist/*.vsix dist/SHA256SUMS" in block["pypi"]          # both projects' files go up
    registry = (ROOT / ".github/workflows/mcp-registry.yml").read_text(encoding="utf-8")
    assert "for dir in . llmpro/pypi; do" in registry and '"https://pypi.org/pypi/$package/$VERSION/json"' in registry
    toml = (ROOT / "releasepro.toml").read_text(encoding="utf-8")
    assert '"llmpro-{v}-py3-none-any.whl", "llmpro-{v}.tar.gz"' in toml


def test_llmpro_goes_wherever_gitpro_goes():
    """0.5.1 (spec 20 section 17): every channel that publishes gitpro names llmpro too, and the
    GitHub release carries llmpro's wheel, sdist and VSIX next to gitpro's."""
    import tomllib
    cfg = tomllib.loads((ROOT / "releasepro.toml").read_text(encoding="utf-8"))["channel"]
    assert {k for k, t in cfg.items() if "also" in t} == set(cfg) - {"github", "site"}
    assert cfg["vscode-marketplace"]["also"] == ["yantrakar.llmpro"] and cfg["openvsx"]["also"] == ["yantrakar/llmpro"]
    assert cfg["vscode-marketplace"]["vsix"] == "{name}-{v}.vsix"
    for kind in ("-py3-none-any.whl", ".tar.gz", ".vsix"):
        assert f"gitpro-{{v}}{kind}" in cfg["github"]["assets"] and f"llmpro-{{v}}{kind}" in cfg["github"]["assets"]

    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    jobs = release.split("\njobs:\n", 1)[1]
    block = {m.group(1): m.group(2) for m in re.finditer(r"^  ([a-z-]+):\n((?:    .*\n|\n)*)", jobs, re.M)}
    build = block["build"]
    assert build.index("npx vsce package --out ../dist/") < build.index("python3 ../scripts/llmpro_vsix.py ../dist") \
        < build.index("sha256sum")
    assert "for vsix in dist/gitpro-*.vsix dist/llmpro-*.vsix; do" in block["openvsx"]
    marketplace = (ROOT / ".github/workflows/marketplace.yml").read_text(encoding="utf-8")
    assert "for vsix in ../dist/gitpro-*.vsix ../dist/llmpro-*.vsix; do" in marketplace
    assert "--packagePath ../dist/*.vsix" not in marketplace and "--packagePath dist/*.vsix" not in release
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert ci.index("npx vsce package\n") < ci.index("python3 ../scripts/llmpro_vsix.py .")


def test_the_llmpro_extension_is_gitpros_renamed():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import llmpro_vsix
    finally:
        sys.path.pop(0)
    import json
    gitpro = json.loads((ROOT / "vscode/package.json").read_text(encoding="utf-8"))
    llmpro = llmpro_vsix.manifest(gitpro)
    assert llmpro["name"] == llmpro["displayName"] == "llmpro" and llmpro["publisher"] == "yantrakar"
    assert {k for k in gitpro if llmpro[k] != gitpro[k]} == set(llmpro_vsix.RENAMED)
    assert len(llmpro["keywords"]) <= 10 and gitpro["description"] in llmpro["description"]
    readme = llmpro_vsix.README.read_text(encoding="utf-8")
    assert "# llmpro for VS Code" in readme and "itemName=yantrakar.gitpro" in readme
