"""The verify action (spec 00, section 4). The release workflow that ships releasepro is gitpro's own,
tested in tests/test_release_workflow.py at the repo root. The file is read as text, so the tests need
nothing beyond pytest."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTION = (ROOT / "action.yml").read_text(encoding="utf-8")


def test_the_action_takes_its_inputs_through_env_and_never_reads_the_token_itself():
    assert re.findall(r"^  ([a-z-]+):\n    description:", ACTION, flags=re.M) == ["version", "config", "wait-minutes"]
    run_lines = [ln for ln in ACTION.splitlines() if "releasepro" in ln and "bin/" in ln]
    assert not any("${{" in ln for ln in run_lines)              # inputs reach the shell as env, never inline
    assert "GH_TOKEN: ${{ github.token }}" in ACTION
    assert 'verify ${VERSION:+"$VERSION"} -c "$CONFIG" --wait "$WAIT"' in ACTION
    assert "using: composite" in ACTION


def test_the_action_installs_the_package_its_folder_belongs_to():
    """The action is releasepro/ in the gitpro repo; pip can install only the repo root, which has the
    pyproject.toml."""
    assert 'bin/pip" install --quiet "$ACTION_PATH/.."' in ACTION
    assert not (ROOT / "pyproject.toml").exists() and (ROOT.parent / "pyproject.toml").exists()
    assert '"releasepro/src/releasepro"' in (ROOT.parent / "pyproject.toml").read_text(encoding="utf-8")


def test_the_action_description_is_one_short_line():
    desc = re.search(r"^description: (.+)$", ACTION, flags=re.M).group(1)
    assert len(desc) <= 120
