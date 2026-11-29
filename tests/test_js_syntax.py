import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.mark.skipif(not shutil.which("node"), reason="node no disponible")
def test_all_javascript_parses():
    from check_js import find_errors

    assert find_errors(ROOT) == []


@pytest.mark.skipif(not shutil.which("node"), reason="node no disponible")
def test_all_handlers_are_parseable_and_global():
    import subprocess

    res = subprocess.run(["node", str(ROOT / "scripts" / "check_handlers.js"), str(ROOT)], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_no_inline_event_handlers_left():
    import re

    pat = re.compile(r"\son(click|change|input|keydown|keyup|error|load|submit|mouseover|focus|blur)\s*=\s*[\"']", re.I)
    offenders = []
    for f in list((ROOT / "templates").glob("*.html")) + list((ROOT / "static" / "js").rglob("*.js")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                offenders.append(f"{f.name}:{i}")
    assert offenders == []
