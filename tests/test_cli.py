"""CLI behaviour: subcommands, exit codes, streams."""

import json
import pathlib
import subprocess
import sys

import pytest

from tests.conftest import EXAMPLES, REPO_ROOT


def run_cli(*args, input_text=None):
    return subprocess.run(
        [sys.executable, "-m", "polyconvert", *args],
        capture_output=True, text=True, input=input_text,
        cwd=str(REPO_ROOT))


def test_help_and_no_args():
    proc = run_cli()
    assert proc.returncode == 2
    assert "convert" in proc.stdout


def test_languages_lists_adapters():
    proc = run_cli("languages")
    assert proc.returncode == 0
    for lang in ("python", "java", "sql", "csharp"):
        assert lang in proc.stdout


def test_convert_file_to_stdout(tmp_path):
    src = EXAMPLES / "sample.py"
    proc = run_cli("convert", str(src), "-t", "javascript", "-q")
    assert proc.returncode == 0, proc.stderr
    assert "function" in proc.stdout or "const" in proc.stdout


def test_convert_stdin():
    proc = run_cli("convert", "-", "-t", "python", "--from", "javascript",
                   input_text="let x = 1;\n")
    assert proc.returncode == 0, proc.stderr
    assert "x" in proc.stdout


def test_convert_output_file(tmp_path):
    out = tmp_path / "out.java"
    proc = run_cli("convert", str(EXAMPLES / "sample.py"), "-t", "java",
                   "-o", str(out), "-q")
    assert proc.returncode == 0, proc.stderr
    assert out.exists() and out.read_text()


def test_json_report(tmp_path):
    proc = run_cli("convert", str(EXAMPLES / "sample.py"), "-t", "php",
                   "--json", "-q")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["success"] is True
    assert data["target_language"] == "php"


def test_report_file(tmp_path):
    rep = tmp_path / "report.json"
    proc = run_cli("convert", str(EXAMPLES / "sample.py"), "-t", "json",
                   "-o", str(tmp_path / "o.json"), "--report", str(rep),
                   "-q")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(rep.read_text())["score"] >= 0


def test_detect():
    proc = run_cli("detect", str(EXAMPLES / "sample.js"))
    assert proc.returncode == 0
    assert proc.stdout.strip() == "javascript"


def test_bad_target_exit_code():
    proc = run_cli("convert", str(EXAMPLES / "sample.py"), "-t", "klingon")
    assert proc.returncode == 1


def test_missing_file_exit_code():
    proc = run_cli("convert", "no-such-file.py", "-t", "java")
    assert proc.returncode != 0


def test_broken_source_exit_code(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n")
    proc = run_cli("convert", str(bad), "-t", "java")
    assert proc.returncode == 1
    assert "error" in proc.stderr


def test_version_subcommand():
    proc = run_cli("version")
    assert proc.returncode == 0
    assert "polyconvert" in proc.stdout


def test_validate_subcommand():
    proc = run_cli("validate", str(EXAMPLES / "sample.py"))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("ok: python")

    bad = pathlib.Path("/tmp/polyconvert_bad_validate.py")
    bad.write_text("def broken(:\n")
    proc = run_cli("validate", str(bad), "--lang", "python")
    assert proc.returncode == 1
    bad.unlink(missing_ok=True)


def test_matrix_subcommand():
    proc = run_cli("matrix")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "ALL PASS" in proc.stderr
