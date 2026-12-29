"""The tag release in .github/workflows/ci.yml: notes from docs/CHANGELOG.md, macOS attached afterwards.

Static checks only (no GitHub API). The release's notes are the version's CHANGELOG section
(scripts/release_notes.py), never GitHub's generated list of pull requests, and the release job
does not wait for the macOS build: release-mac uploads the DMGs once that job has finished.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from release_notes import section  # noqa: E402

JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def _step(job, name):
    return next(step for step in JOBS[job]["steps"] if step.get("name") == name)


def test_release_does_not_wait_for_macos():
    assert "build-mac" not in JOBS["release"]["needs"]
    assert set(JOBS["release"]["needs"]) == {"build-linux-x64", "build-linux-arm64", "build-windows"}
    files = _step("release", "Create GitHub Release")["with"]["files"]
    assert ".dmg" not in files


def test_macos_dmgs_are_attached_after_the_release():
    job = JOBS["release-mac"]
    assert set(job["needs"]) == {"release", "build-mac"}
    assert job["if"] == JOBS["release"]["if"]
    assert job["permissions"] == {"contents": "write"}
    upload = _step("release-mac", "Upload DMGs")["run"]
    assert upload.startswith('gh release upload "$GITHUB_REF_NAME" artifacts/mac/*.dmg')


def test_release_notes_are_the_changelog_section():
    create = _step("release", "Create GitHub Release")["with"]
    assert create["generate_release_notes"] is False
    assert "body" not in create
    assert create["body_path"] == "${{ runner.temp }}/release-notes.md"
    notes = _step("release", "Release notes from the changelog")["run"]
    assert 'python3 scripts/release_notes.py "${GITHUB_REF_NAME#v}"' in notes
    assert '> "$RUNNER_TEMP/release-notes.md"' in notes
    assert (ROOT / ".github" / "release-downloads.md").read_text(encoding="utf-8").startswith("### 📦 Downloads")


def test_the_notes_step_always_runs_before_the_release_is_created():
    """The tests below run the notes step's script; this pins that the release job runs it, and runs it first.

    The release action falls back to an empty body when body_path is missing, so a notes step that was skipped, made
    conditional, allowed to fail, or moved after the release would publish without notes and the job would stay green.
    """
    names = [step.get("name") for step in JOBS["release"]["steps"]]
    assert names.index("Release notes from the changelog") < names.index("Create GitHub Release"), names
    assert set(_step("release", "Release notes from the changelog")) == {"name", "run"}


def test_section_stops_at_the_next_version_and_drops_the_separator():
    text = "# Changelog\n---\n## [Unreleased]\n\n---\n## [1.0.0] — x\n### Added\n- a\n\n---\n## [0.9.0] — y\n- b\n"
    assert section(text, "1.0.0") == "### Added\n- a"
    assert section(text, "0.9.0") == "- b"
    assert section(text, "2.0.0") == ""
    # The version matches exactly: 1.0.0 is not the 1.0.0-rc1 section above it.
    rc = "## [1.0.0-rc1] — x\n- rc\n\n---\n## [1.0.0] — y\n- final\n"
    assert section(rc, "1.0.0") == "- final"
    assert section("## [1.0.0-rc1] — x\n- rc\n", "1.0.0") == ""


def test_the_current_version_has_a_changelog_section():
    """A tag of package.json's version always finds its notes (the release step fails otherwise)."""
    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "release_notes.py"), f"v{version}"],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("### ")


def test_a_missing_section_fails(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## [0.1.0]\n- a\n", encoding="utf-8")
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "release_notes.py"), "0.2.0", str(changelog)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert "no section for 0.2.0" in result.stderr


def _run_notes_step(tmp_path, tag, changelog):
    """The release job's notes step as ci.yml has it, run as GitHub runs a bash step (-e, pipefail)."""
    for rel in ("scripts/release_notes.py", ".github/release-downloads.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text((ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    script = _step("release", "Release notes from the changelog")["run"]
    env = {"PATH": os.environ["PATH"], "GITHUB_REF_NAME": tag, "RUNNER_TEMP": str(tmp_path)}
    result = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                            cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    return result, tmp_path / "release-notes.md"


def test_the_notes_step_fails_without_a_section(tmp_path):
    result, _ = _run_notes_step(tmp_path, "v2.0.0", "## [1.0.0] — x\n- a\n")
    assert result.returncode != 0
    assert "no section for 2.0.0" in result.stderr


def test_the_notes_step_writes_the_section_then_the_downloads(tmp_path):
    result, notes = _run_notes_step(tmp_path, "v1.0.0", "## [1.0.0] — x\n### Added\n- a\n")
    assert result.returncode == 0, result.stderr
    body = notes.read_text(encoding="utf-8")
    downloads = (ROOT / ".github" / "release-downloads.md").read_text(encoding="utf-8")
    assert body.startswith("## OmniBioAI Studio v1.0.0\n\n### Added\n- a\n")
    assert body.endswith(downloads.replace("<version>", "1.0.0"))


@pytest.mark.parametrize("tag,version", [("v1.0.0", "1.0.0"), ("v1.1.0-beta", "1.1.0-beta")])
def test_the_notes_name_the_release_version_not_a_placeholder(tmp_path, tag, version):
    """The downloads text names some files by <version>; the published notes carry the version itself.

    The notes step fails when a <version> is left, so that case fails here on the return code. The angle-bracket
    assertion catches what the step does not look for, such as a misspelled placeholder: <ver> passes the step and
    fails this assertion. Keep both, and change them together.
    """
    assert "<version>" in (ROOT / ".github" / "release-downloads.md").read_text(encoding="utf-8")
    result, notes = _run_notes_step(tmp_path, tag, f"## [{version}] — x\n### Added\n- a\n")
    assert result.returncode == 0, result.stderr
    body = notes.read_text(encoding="utf-8")
    assert "<" not in body and ">" not in body, [line for line in body.splitlines() if "<" in line or ">" in line]
    assert f"`*Studio-{version}.dmg`" in body


def test_the_notes_step_fails_if_a_placeholder_is_left(tmp_path):
    result, _ = _run_notes_step(tmp_path, "v1.0.0", "## [1.0.0] — x\n- uses <version>\n")
    assert result.returncode != 0
    assert "release notes still contain <version>" in result.stderr


def test_the_downloads_text_names_no_release_stage():
    """Every release's notes end with this text, so it says nothing about a release stage or early access.

    Its sections are pinned, so a new section fails whatever it is called; the words cover the existing ones.
    """
    text = (ROOT / ".github" / "release-downloads.md").read_text(encoding="utf-8")
    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings == ["### 📦 Downloads", "### 🚀 Quick Start", "### 📋 Requirements"], headings
    stage = re.compile(r"\b(alpha|beta|pre-?release|preview|early access|release candidate|nightly)\b", re.I)
    assert not stage.search(text), stage.findall(text)


def _is_prerelease(expression, tag):
    """The release step's prerelease expression, evaluated for a tag the way Actions does: contains() is a substring test."""
    inner = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", expression).group(1)
    terms = re.split(r"\s*\|\|\s*", inner)
    words = [re.fullmatch(r"contains\(github\.ref_name, '([a-z]+)'\)", term).group(1) for term in terms]
    return any(word in tag for word in words)


def test_only_a_beta_or_alpha_tag_is_a_prerelease():
    """v1.0.0 publishes as a full release; a -beta or -alpha tag as a prerelease (the tag CI decides from the tag alone)."""
    expression = _step("release", "Create GitHub Release")["with"]["prerelease"]
    assert expression == "${{ contains(github.ref_name, 'beta') || contains(github.ref_name, 'alpha') }}"
    assert not _is_prerelease(expression, "v1.0.0")
    assert not _is_prerelease(expression, "v1.2.3")
    assert _is_prerelease(expression, "v1.1.0-beta")
    assert _is_prerelease(expression, "v1.1.0-alpha.1")
