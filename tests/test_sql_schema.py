"""Cada consulta SQL escrita en el código tiene que encajar con las tablas que crea el bot.

Las que ya fallaban (módulos heredados que crean sus tablas al usarse) están en ``known_sql_errors.json``.
"""

import ast
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH)\b")
CREATE = """
import asyncio, os, sys, logging
sys.path.insert(0, os.getcwd()); logging.disable(logging.CRITICAL)
import aiohttp, discord
from discord.ext import commands, tasks
tasks.Loop.start = lambda self, *a, **k: None
from utils.config import ConfigManager
from utils.database import Database
from utils.i18n import I18n
async def main():
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.all(), help_command=None)
    bot.super_owner_id = 1; bot.session = aiohttp.ClientSession()
    bot.db = Database(); await bot.db.setup(); bot.config = ConfigManager(bot); bot.i18n = I18n(bot)
    for name in sorted(os.listdir("cogs")):
        if name.endswith(".py"): await bot.load_extension("cogs." + name[:-3])
    await asyncio.sleep(1)
    await bot.session.close(); await bot.db.close()
asyncio.run(main())
import dashboard_server
dashboard_server.init_db()
os._exit(0)
"""


def _queries():
    files = list(ROOT.glob("*.py")) + [p for d in ("cogs", "utils", "webapp") for p in (ROOT / d).rglob("*.py")]
    for path in sorted(files):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        inside = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside and START.match(node.value):
                if "{" not in node.value and re.search(r"\b(FROM|INTO|SET)\b", node.value):
                    yield f"{path.relative_to(ROOT)}:{node.lineno}", node.value.strip().rstrip(";")


def test_every_query_fits_the_tables(tmp_path):
    database = tmp_path / "bot.db"
    env = dict(os.environ, DISCORD_TOKEN="dummy", SUPER_OWNER_ID="1", DISCORD_CLIENT_ID="1", DISCORD_CLIENT_SECRET="x",
               INTERNAL_API_TOKEN="x", SESSION_SECRET="x", PRIVACY_SECRET_PEPPER="x", DATABASE_PATH=str(database))
    subprocess.run([sys.executable, "-c", CREATE], cwd=ROOT, env=env, check=True, capture_output=True, timeout=180)
    con = sqlite3.connect(database)
    bad = {}
    for where, sql in _queries():
        try:
            con.execute("EXPLAIN " + sql, [None] * sql.count("?"))
        except sqlite3.OperationalError as exc:
            bad[" ".join(sql.split())] = f"{where}: {exc}"
        except sqlite3.Error:
            pass
    known = HERE_KNOWN.read_text(encoding="utf-8") if HERE_KNOWN.exists() else "[]"
    if os.environ.get("WRITE_KNOWN"):
        Path(os.environ["WRITE_KNOWN"]).write_text(json.dumps(sorted(bad), indent=1, ensure_ascii=False), encoding="utf-8")
        return
    new = {k: v for k, v in bad.items() if k not in set(json.loads(known))}
    assert not new, "consultas que no encajan:\n" + "\n".join(f"{v}\n    {k[:140]}" for k, v in new.items())


HERE_KNOWN = Path(__file__).with_name("known_sql_errors.json")
