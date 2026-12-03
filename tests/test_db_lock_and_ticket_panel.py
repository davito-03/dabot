"""Arreglos del 2026-11-30.

- Panel de tickets: el enlace «Registro: … → Tickets» es opcional y el pie se puede quitar.
- ConfigManager.load_config no escribe: un INSERT síncrono en el bucle de eventos se
  quedaba esperando al COMMIT de la conexión aiosqlite del propio bot (que no podía
  correr con el bucle bloqueado) y el bot se desconectaba de Discord.
- Database.execute_returning cierra su sentencia antes de ceder el control: si no, el
  COMMIT de otra corrutina fallaba con «SQL statements in progress».
"""
import asyncio
import sqlite3
import time

from cogs.tickets import ticket_panel_payloads
from utils.config import ConfigManager
from utils.database import Database

CATS = [{"label": "Soporte General", "emoji": "📩", "description": "Ayuda general"}]


def test_ticket_panel_has_no_log_link_by_default():
    main = ticket_panel_payloads({"panel": {"title": "NOCTIS", "footer": "Noctis"}, "categories": CATS})[0]
    assert "Registro:" not in main["description"]
    assert "**Soporte General** — Ayuda general" in main["description"]
    assert main["footer"] == {"text": "Noctis"}


def test_ticket_panel_log_link_is_opt_in():
    cfg = {"panel": {"show_log_link": True}, "categories": CATS}
    main = ticket_panel_payloads(cfg)[0]
    assert main["description"].rstrip().endswith("→ Tickets")
    assert "Registro: " in main["description"]


def test_ticket_panel_footer_empty_means_no_footer():
    without = ticket_panel_payloads({"panel": {"footer": ""}, "categories": CATS})[0]
    assert "footer" not in without
    blank = ticket_panel_payloads({"panel": {"footer": "   "}, "categories": CATS})[0]
    assert "footer" not in blank
    default = ticket_panel_payloads({"panel": {}, "categories": CATS})[0]
    assert default["footer"] == {"text": "Dabot · dabot.davito.es"}


def test_ticket_panel_without_categories_has_no_dangling_blank_lines():
    main = ticket_panel_payloads({"panel": {"description": "Hola"}, "categories": []})[0]
    assert not main["description"].endswith("\n")


def test_load_config_never_writes_and_does_not_wait_for_writers(tmp_path, monkeypatch):
    db_path = str(tmp_path / "cfg.db")
    monkeypatch.setenv("DATABASE_PATH", db_path)
    cm = ConfigManager(bot=None)

    # Otra conexión con el bloqueo de escritura cogido (como aiosqlite entre execute y commit).
    other = sqlite3.connect(db_path, timeout=0)
    other.execute("PRAGMA journal_mode=WAL")
    other.execute("BEGIN IMMEDIATE")
    other.execute("INSERT INTO guild_configs (guild_id, config_json) VALUES (1, '{}')")
    try:
        start = time.monotonic()
        data = cm.load_config(424242)
        elapsed = time.monotonic() - start
    finally:
        other.rollback()
        other.close()

    assert elapsed < 1.0, f"load_config esperó {elapsed:.1f}s al bloqueo de escritura"
    assert data["prefix"]
    rows = sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM guild_configs").fetchone()[0]
    assert rows == 0  # leer no crea la fila; la crea el primer guardado

    assert cm.save_full_config(424242, data)
    rows = sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM guild_configs").fetchone()[0]
    assert rows == 1


def test_execute_returning_does_not_break_other_commits(tmp_path):
    async def go():
        db = Database(str(tmp_path / "r.db"))
        await db.execute("CREATE TABLE message_count (user_id INTEGER, guild_id INTEGER, count INTEGER, PRIMARY KEY (user_id, guild_id))")
        await db.execute("CREATE TABLE ticket_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT)")

        async def count(i):
            return await db.execute_returning(
                """INSERT INTO message_count (user_id, guild_id, count) VALUES (?, 1, 1)
                   ON CONFLICT(user_id, guild_id) DO UPDATE SET count = count + 1
                   RETURNING count""",
                i % 3,
            )

        async def store(i):
            return await db.execute("INSERT INTO ticket_messages (content) VALUES (?)", f"m{i}")

        jobs = []
        for i in range(60):
            jobs += [count(i), store(i)]
        results = await asyncio.gather(*jobs, return_exceptions=True)
        stored = await db.fetch("SELECT COUNT(*) FROM ticket_messages")
        total = await db.fetch("SELECT SUM(count) FROM message_count")
        await db.close()
        return results, stored[0], total[0]

    results, stored, total = asyncio.run(go())
    errors = [r for r in results if isinstance(r, Exception)]
    assert not errors, errors[:3]
    assert stored == 60
    assert total == 60


def test_failed_write_does_not_leave_the_database_locked(tmp_path):
    """Una escritura que falla no puede dejar bloqueada la base para la web ni para la economía."""

    async def run():
        db = Database(str(tmp_path / "bot.db"))
        await db.execute("CREATE TABLE cosas (id INTEGER PRIMARY KEY)")
        await db.execute("INSERT INTO cosas (id) VALUES (1)")
        try:
            await db.execute("INSERT INTO cosas (id) VALUES (1)")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("la clave repetida tenía que fallar")
        other = sqlite3.connect(db.db_name, timeout=0.2)
        try:
            other.execute("INSERT INTO cosas (id) VALUES (2)")
            other.commit()
        finally:
            other.close()
            await db.close()

    asyncio.run(run())
