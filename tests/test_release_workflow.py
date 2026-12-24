"""The tag release in .github/workflows/ci.yml: notes from docs/CHANGELOG.md, macOS attached afterwards.

Static checks only (no GitHub API). The release's notes are the version's CHANGELOG section
(scripts/release_notes.py), never GitHub's generated list of pull requests, and the release job
does not wait for the macOS build: release-mac uploads the DMGs once that job has finished.
"""
import json
import subprocess
import sys
from pathlib import Path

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


def test_section_stops_at_the_next_version_and_drops_the_separator():
    text = "# Changelog\n---\n## [Unreleased]\n\n---\n## [1.0.0] — x\n### Added\n- a\n\n---\n## [0.9.0] — y\n- b\n"
    assert section(text, "1.0.0") == "### Added\n- a"
    assert section(text, "0.9.0") == "- b"
    assert section(text, "2.0.0") == ""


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
