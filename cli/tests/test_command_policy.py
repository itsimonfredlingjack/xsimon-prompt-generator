"""Command classification and argument policy tests."""

from __future__ import annotations

from xsimon.command_policy import (
    CommandClass,
    classify_command,
    validate_args_paths,
    validate_argv_shape,
)


def test_pytest_allowed():
    c = classify_command(["pytest", "-q", "tests/test_x.py"])
    assert c.allowed
    assert c.category is CommandClass.VALIDATION


def test_python_m_pytest_allowed():
    c = classify_command(["python3", "-m", "pytest", "-q"])
    assert c.allowed
    assert c.category is CommandClass.VALIDATION


def test_python_c_blocked():
    c = classify_command(["python3", "-c", "print(1)"])
    assert not c.allowed
    assert c.category is CommandClass.BLOCKED_INTERPRETER


def test_python_script_blocked():
    c = classify_command(["python3", "script.py"])
    assert not c.allowed


def test_python_m_pip_blocked():
    c = classify_command(["python3", "-m", "pip", "install", "x"])
    assert not c.allowed
    assert c.category is CommandClass.BLOCKED_INSTALL


def test_ruff_mypy_compileall():
    assert classify_command(["ruff", "check", "."]).allowed
    assert classify_command(["mypy", "src"]).allowed
    assert classify_command(["python3", "-m", "compileall", "src"]).allowed


def test_git_status_allowed():
    c = classify_command(["git", "status", "--short"])
    assert c.allowed
    assert c.category is CommandClass.READ_ONLY_INSPECTION


def test_git_diff_log_allowed():
    assert classify_command(["git", "diff"]).allowed
    assert classify_command(["git", "log", "-1"]).allowed
    assert classify_command(["git", "ls-files"]).allowed
    assert classify_command(["git", "branch", "--show-current"]).allowed


def test_git_mutation_blocked():
    for sub in ("add", "commit", "push", "pull", "reset", "checkout", "clean"):
        c = classify_command(["git", sub])
        assert not c.allowed, sub
        assert c.category is CommandClass.BLOCKED_GIT_MUTATION


def test_shell_exec_blocked():
    for exe in ("bash", "sh", "zsh", "env", "xargs"):
        c = classify_command([exe, "-c", "true"])
        assert not c.allowed


def test_network_blocked():
    assert not classify_command(["curl", "https://x"]).allowed
    assert not classify_command(["wget", "https://x"]).allowed


def test_sudo_docker_blocked():
    assert not classify_command(["sudo", "ls"]).allowed
    assert not classify_command(["docker", "ps"]).allowed


def test_rm_blocked():
    assert not classify_command(["rm", "-rf", "x"]).allowed


def test_unknown_blocked():
    c = classify_command(["totally-unknown-tool-xyz"])
    assert not c.allowed
    assert c.category is CommandClass.BLOCKED_UNKNOWN


def test_npm_install_blocked_test_allowed():
    assert not classify_command(["npm", "install"]).allowed
    assert classify_command(["npm", "test"]).allowed


def test_argv_path_separator_in_exe():
    assert validate_argv_shape(["./tool"]) == "EXECUTABLE_PATH_NOT_ALLOWED"
    assert validate_argv_shape(["/usr/bin/pytest"]) == "EXECUTABLE_PATH_NOT_ALLOWED"


def test_external_path_args():
    assert validate_args_paths(["pytest", "/etc/passwd"]) == "EXTERNAL_PATH_ARGUMENT"
    assert validate_args_paths(["pytest", "../escape"]) == "EXTERNAL_PATH_ARGUMENT"
    assert validate_args_paths(["pytest", "--out=/tmp/x"]) == "EXTERNAL_PATH_ARGUMENT"
    assert validate_args_paths(["pytest", "tests/foo.py"]) is None


def test_nul_and_empty():
    assert validate_argv_shape([]) == "EMPTY_ARGV"
    assert validate_argv_shape(["py\x00test"]) == "NUL_BYTE"
