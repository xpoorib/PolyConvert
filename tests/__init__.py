"""Test package marker.

Makes ``tests`` an importable package so that ``from tests.conftest import
...`` works regardless of how pytest is invoked (bare ``pytest`` entry point
does not put the repository root on ``sys.path``; ``python -m pytest`` only
does so incidentally via the current directory).
"""
