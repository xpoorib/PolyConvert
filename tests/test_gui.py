"""GUI module: importable headless, graceful main()."""

import pytest

import polyconvert.gui.app as app


def test_gui_module_imports():
    assert hasattr(app, "main")
    assert hasattr(app, "PolyConvertApp")


def test_gui_main_headless():
    """Without tkinter, main() must exit 3 with an install hint."""
    if app.TK_AVAILABLE:
        pytest.skip("tkinter available; interactive launch not tested")
    rc = app.main([])
    assert rc == 3


def test_cli_gui_subcommand_headless():
    if app.TK_AVAILABLE:
        pytest.skip("tkinter available")
    import subprocess, sys
    from tests.conftest import REPO_ROOT
    proc = subprocess.run([sys.executable, "-m", "polyconvert", "gui"],
                          capture_output=True, text=True, cwd=str(REPO_ROOT))
    assert proc.returncode == 3
    assert "tkinter" in proc.stderr
