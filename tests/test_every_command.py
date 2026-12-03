"""Ningún comando puede romperse por un error de programación: se ejecutan todos, con sus botones.

Los fallos que ya existían están en ``known_command_errors.json``. Si arreglas uno, bórralo de ahí.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PROGRAMMING = {
    "TypeError", "NameError", "AttributeError", "KeyError", "UnboundLocalError", "ImportError", "ModuleNotFoundError",
    "IndexError", "OperationalError", "IntegrityError", "ProgrammingError", "InterfaceError",
}


def _errors(record):
    for error in (record or {}).get("errors", []):
        yield error
    for child in (record or {}).get("more", []) + (record or {}).get("next", []):
        yield from _errors(child)


@pytest.mark.parametrize("database", ["nueva"])
def test_no_command_breaks(tmp_path, database):
    pytest.importorskip("cryptography")
    out = tmp_path / "salida.json"
    env = dict(os.environ, DISCORD_TOKEN="dummy", SUPER_OWNER_ID="111", DISCORD_CLIENT_ID="1", DISCORD_CLIENT_SECRET="x",
               INTERNAL_API_TOKEN="x", SESSION_SECRET="x", PRIVACY_SECRET_PEPPER="x", DATABASE_PATH=str(tmp_path / "lab.db"))
    run = subprocess.run([sys.executable, str(HERE / "command_lab.py"), str(out)], cwd=HERE.parent, env=env,
                         capture_output=True, text=True, timeout=900)
    assert out.exists(), run.stdout[-1500:] + run.stderr[-1500:]
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["slash"]) > 400 and len(data["prefix"]) > 300, "el laboratorio no llegó a ejecutar los comandos"
    known = set(json.loads((HERE / "known_command_errors.json").read_text(encoding="utf-8")))
    new = {}
    for section in data.values():
        for name, record in section.items():
            for error in _errors(record):
                key = f"{error['type']} {error['at']}"
                if error["type"] in PROGRAMMING and key not in known:
                    new.setdefault(f"{key}: {error['msg'][:100]}", name)
    assert not new, "errores nuevos:\n" + "\n".join(f"{command}: {error}" for error, command in new.items())
