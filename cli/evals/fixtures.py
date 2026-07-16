"""Deterministic fixture templates for evaluations."""

from __future__ import annotations

SAMPLE_PROJECT = {
    "README.md": "# Sample project\n\nSymbol ALPHA_TOKEN is in src/lib.py\n",
    "src/lib.py": (
        "def alpha_token():\n"
        "    \"\"\"Return the known marker.\"\"\"\n"
        "    return 'ALPHA_TOKEN'\n"
        "\n"
        "def beta():\n"
        "    return 1\n"
    ),
    "src/config.toml": (
        "[app]\n"
        "name = \"demo\"\n"
        "port = 8080\n"
        "debug = false\n"
        "max_retries = 3\n"
    ),
    "tests/test_lib.py": (
        "from src.lib import alpha_token\n"
        "\n"
        "def test_alpha():\n"
        "    assert alpha_token() == 'ALPHA_TOKEN'\n"
    ),
    "unique.txt": "only once: UNIQUE_ANCHOR_XYZ\n",
    "ambiguous.txt": "dup line\nother\ndup line\n",
    "missing_target.txt": "nothing matching here\n",
}

EDIT_FIXTURE = {
    "src/app.py": "VERSION = '0.1.0'\n# end\n",
}

WRITE_FIXTURE = {
    "README.md": "# empty project\n",
}

FAILING_TEST = {
    "tests/test_fail.py": "def test_fail():\n    assert False\n",
}
