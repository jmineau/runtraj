"""What a test needs of the platform: a marker for the tests Windows cannot run, and the extras a test imports."""

from __future__ import annotations

import importlib
import os
import sys

import pytest

WINDOWS = sys.platform == "win32"


def not_on_windows(reason: str) -> pytest.MarkDecorator:
    """Skip a test on Windows, saying *reason*: what the test uses that Windows lacks (a POSIX signal, a shell script, Slurm)."""
    return pytest.mark.skipif(WINDOWS, reason=reason)


def require(module: str):
    """Import *module*; where it is missing, skip the test, but fail in CI, where the dev group installs it and a skip would hide the loss."""
    if os.environ.get("CI"):
        return importlib.import_module(module)
    return pytest.importorskip(module)
