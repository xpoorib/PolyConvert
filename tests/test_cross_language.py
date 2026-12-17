"""Representative cross-language conversions: success + target reparse."""

import py_compile
import pathlib
import subprocess
import tempfile

import pytest

from tests.conftest import EXAMPLES, assert_ok, assert_reparses, convert

# (source, target) pairs exercised in both directions
PAIRS = [
    ("python", "javascript"),
    ("javascript", "python"),
    ("python", "typescript"),
    ("python", "php"),
    ("php", "python"),
    ("python", "java"),
    ("java", "python"),
    ("python", "csharp"),
    ("csharp", "python"),
    ("python", "json"),
    ("json", "python"),
    ("python", "sql"),
    ("sql", "python"),
    ("javascript", "java"),
    ("java", "javascript"),
    ("typescript", "php"),
]


@pytest.fixture(scope="module")
def sources():
    """Native samples plus generated sources for the other languages."""
    out = {
        "python": (EXAMPLES / "sample.py").read_text(encoding="utf-8"),
        "javascript": (EXAMPLES / "sample.js").read_text(encoding="utf-8"),
    }
    for sid in ("typescript", "php", "java", "csharp", "json", "sql"):
        r = convert(out["python"], sid, source="python",
                    filename="sample.py")
        if r.success and r.output.strip():
            out[sid] = r.output
    return out


@pytest.mark.parametrize("src,tgt", PAIRS)
def test_pair(src, tgt, sources):
    if src not in sources:
        pytest.skip(f"no sample source for {src}")
    r = assert_ok(convert(sources[src], tgt, source=src,
                          filename=f"sample.{src}"))
    assert_reparses(r, tgt)


def test_python_output_compiles(sample_py):
    r = assert_ok(convert(sample_py, "python", source="python"))
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
        fh.write(r.output)
        path = fh.name
    py_compile.compile(path, doraise=True)


def test_js_output_passes_node(sample_js):
    node = pathlib.Path("/usr/local/bin/node")
    if not node.exists():
        pytest.skip("node not installed")
    r = assert_ok(convert(sample_js, "javascript", source="javascript"))
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(r.output)
        path = fh.name
    proc = subprocess.run([str(node), "--check", path],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
