"""Package import and console entry point smoke tests."""

from __future__ import annotations

import subprocess
import sys

import xsimon
from xsimon.cli import build_parser, main


def test_package_import_version():
    assert xsimon.__version__
    assert isinstance(xsimon.__version__, str)


def test_console_entry_point_help():
    result = subprocess.run(
        [sys.executable, "-m", "xsimon", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "xsimon" in result.stdout.lower() or "usage" in result.stdout.lower()


def test_console_entry_point_version():
    result = subprocess.run(
        [sys.executable, "-m", "xsimon", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "xsimon" in result.stdout
    assert xsimon.__version__ in result.stdout


def test_build_parser_accepts_flags():
    parser = build_parser()
    args = parser.parse_args(["--health", "--model", "m1", "-p", "hi"])
    assert args.health is True
    assert args.model == "m1"
    assert args.prompt == "hi"


def test_main_help_exits_zero():
    # argparse --help raises SystemExit(0)
    code = main(["--help"])
    assert code == 0
