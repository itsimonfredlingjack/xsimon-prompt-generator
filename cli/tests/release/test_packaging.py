"""Packaging and clean-install smoke tests."""

from __future__ import annotations

import subprocess
import sys
import venv
from pathlib import Path

CLI_ROOT = Path(__file__).resolve().parents[2]


def test_version_is_0_9_x():
    import xsimon

    assert xsimon.__version__.startswith("0.9.")
    # Phase 9 Signal Console minor line
    parts = xsimon.__version__.split(".")
    assert int(parts[1]) >= 9


def test_build_wheel_and_clean_install(tmp_path: Path):
    """Build sdist/wheel and install wheel into a fresh venv."""
    # build
    dist = tmp_path / "dist"
    dist.mkdir()
    build = subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(dist)],
        cwd=str(CLI_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if build.returncode != 0:
        # try installing build first
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "build", "-q"],
            check=False,
        )
        build = subprocess.run(
            [sys.executable, "-m", "build", "--outdir", str(dist)],
            cwd=str(CLI_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    assert build.returncode == 0, build.stdout + build.stderr
    wheels = list(dist.glob("xsimon-*.whl"))
    sdists = list(dist.glob("xsimon-*.tar.gz"))
    assert wheels, "wheel missing"
    assert sdists, "sdist missing"

    # audit wheel name does not embed secrets
    whl = wheels[0]
    assert "api_key" not in whl.name.lower()

    # clean venv install
    venv_dir = tmp_path / "clean"
    venv.create(venv_dir, with_pip=True)
    pip = venv_dir / "bin" / "pip"
    xsimon_bin = venv_dir / "bin" / "xsimon"
    py = venv_dir / "bin" / "python"
    inst = subprocess.run(
        [str(pip), "install", str(whl), "-q"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inst.returncode == 0, inst.stdout + inst.stderr
    assert xsimon_bin.is_file()

    ver = subprocess.run(
        [str(xsimon_bin), "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ver.returncode == 0
    assert "0.9.0" in ver.stdout or "0.9." in ver.stdout

    help_r = subprocess.run(
        [str(xsimon_bin), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_r.returncode == 0
    assert "xsimon" in help_r.stdout.lower()
    # no production bypass flags
    for banned in ("--yes", "--force", "--unsafe", "--accept-all"):
        assert banned not in help_r.stdout

    mod = subprocess.run(
        [str(py), "-m", "xsimon", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mod.returncode == 0
    assert "0.9." in mod.stdout

    # health against offline is non-zero but entry point works
    health = subprocess.run(
        [str(xsimon_bin), "--health", "--base-url", "http://127.0.0.1:1/v1", "--timeout", "0.3"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert health.returncode != 0 or "status" in (health.stdout + health.err).lower()


def test_docs_exist():
    for name in (
        "README.md",
        "SECURITY.md",
        "THREAT_MODEL.md",
        "THIRD_PARTY_NOTICES.md",
        "CHANGELOG.md",
        "RELEASE_CHECKLIST.md",
    ):
        assert (CLI_ROOT / name).is_file(), name


def test_readme_mentions_six_tools():
    text = (CLI_ROOT / "README.md").read_text(encoding="utf-8")
    for t in ("list_files", "read_file", "grep", "edit_file", "write_file", "shell"):
        assert t in text
    # Document that production has no accept-all bypass; do not require
    # the string to be absent from explanatory prose.
    assert "no production" in text.lower() or "confirmation" in text.lower()
