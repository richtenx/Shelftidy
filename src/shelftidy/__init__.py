"""Shelftidy: organise audiobook files into tidy folders."""

from importlib.metadata import version

# The version number lives in one place only: pyproject.toml.
# This line reads it from there, so the two can never disagree.
__version__ = version("shelftidy")
