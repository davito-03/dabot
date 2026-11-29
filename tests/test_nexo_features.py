"""Engine and command checks for the Nexo systems ported in this phase.

The database is always a temporary file. NEXO_FEATURES is set only inside
this process.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sqlite3
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ["NEXO_FEATURES"] = "1"
os.environ["NEXO_ECONOMY_OPEN"] = "1"

from utils.nexo_backup import create_backup, restore_backup
from utils.nexo_capture import CaptureError, catch_wild, evolve_pet
from utils.nexo_casino_tables import CasinoFloor
from utils.nexo_gym import GymError, attack_raid, challenge_gym, finish_league
from utils.nexo_idle import IdleError, claim
from utils.nexo_minigames import MinigameError, open_bet, pay_hangman, settle_bet
from utils.nexo_neko import PROVIDER_ORDER, RateLimit, answer
from utils.nexo_rpg import battle
from utils.nexo_schema import ensure_runtime_schema


class _Response:
    def __init__(self):
        self.messages = []

    async def send_message(self, content=None, **_kwargs):
        self.messages.append(content)


def _interaction(user_id="7", guild_id="g", ident=1):
    return SimpleNamespace(
        id=ident,
        user=SimpleNamespace(id=int(user_id), display_name="T", mention="<@7>"),
        guild_id=guild_id,
        response=_Response(),
    )


def _bot(path):
    return SimpleNamespace(db=SimpleNamespace(db_name=str(path)))


def _db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    ensure_runtime_schema(con)
    return con


def _wallet(path: Path, user="7") -> int:
    con = sqlite3.connect(path)
    row = con.execute("SELECT wallet FROM economy WHERE user_id = ?", (user,)).fetchone()
    con.close()
    return 0 if row is None else int(row[0])


def test_capture_spends_one_ball_and_obeys_cooldown(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, ?)", (json.dumps({"pokeball": 1}),))
    con.commit()
    rng = random.Random(1)
    rng.random = lambda: 0.0
    caught = catch_wild(con, "g", "7", ball="pokeball", rng=rng, species_id="pidgey", now_ms=1_000)
    assert caught["success"] is True
    assert con.execute("SELECT COUNT(*) FROM user_pets").fetchone()[0] == 1
    assert json.loads(con.execute("SELECT inventory FROM economy").fetchone()[0]) == {}
    with pytest.raises(CaptureError):
        catch_wild(con, "g", "7", ball="pokeball", rng=rng, species_id="pidgey", now_ms=2_000)
    assert con.execute("SELECT COUNT(*) FROM user_pets").fetchone()[0] == 1
    con.close()


def test_level_evolution_happens_once(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    con.execute(
        """INSERT INTO user_pets (guild_id, user_id, pet_type, name, level, created_at, is_active)
           VALUES ('g', '7', 'snubbull', 'Snubbull', 23, 1, 1)"""
    )
    con.commit()
    pet_id = con.execute("SELECT id FROM user_pets").fetchone()[0]
    result = evolve_pet(con, "g", "7", pet_id)
    assert result == {"from": "snubbull", "to": "granbull"}
    with pytest.raises(CaptureError):
        evolve_pet(con, "g", "7", pet_id)
    assert con.execute("SELECT pet_type FROM user_pets").fetchone()[0] == "granbull"
    con.close()


def test_gym_reward_is_blocked_by_the_leader_cooldown(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    con.execute(
        """INSERT INTO user_pets (guild_id, user_id, pet_type, name, level, created_at, is_active)
           VALUES ('g', '7', 'snorlax', 'Snorlax', 80, 1, 1)"""
    )
    con.commit()
    pet_id = con.execute("SELECT id FROM user_pets").fetchone()[0]
    first = challenge_gym(con, "g", "7", "brock", pet_id, now_ms=10_000)
    assert first["won"] is True
    assert first["paid"] == 2500
    with pytest.raises(GymError):
        challenge_gym(con, "g", "7", "brock", pet_id, now_ms=20_000)
    assert con.execute("SELECT wallet FROM economy").fetchone()[0] == 2500
    con.close()


def test_champion_prize_and_raid_rewards_are_single(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    con.execute(
        """INSERT INTO user_pets (guild_id, user_id, pet_type, name, level, created_at, is_active)
           VALUES ('g', '7', 'snorlax', 'Snorlax', 50, 1, 1)"""
    )
    con.execute(
        """INSERT INTO pokemon_raids
           (guild_id, raid_id, boss_species_id, boss_name, max_hp, current_hp, level, reward_coins, status, started_at, expires_at)
           VALUES ('g', 'raid-1', 'mewtwo', 'Mewtwo', 100, 100, 70, 800000, 'active', 1, 9000000000000)"""
    )
    con.commit()
    pet_id = con.execute("SELECT id FROM user_pets").fetchone()[0]
    for badge in ("lorelei_suprema", "bruno_supremo", "agatha_suprema", "lance_supremo"):
        con.execute(
            "INSERT INTO user_gym_badges (guild_id, user_id, badge_id, beaten_at) VALUES ('g', '7', ?, 1)",
            (badge,),
        )
    con.commit()
    assert finish_league(con, "g", "7", now_ms=5)["paid"] == 10_000_000
    assert finish_league(con, "g", "7", now_ms=6)["paid"] == 0
    killed = attack_raid(con, "g", "7", pet_id, now_ms=1_000, raid_id="raid-1")
    assert killed["defeated"] is True
    assert sum(item["coins"] for item in killed["paid"]) >= 10_000
    wallet_after = con.execute("SELECT wallet FROM economy").fetchone()[0]
    with pytest.raises(GymError):
        attack_raid(con, "g", "7", pet_id, now_ms=2_000, raid_id="raid-1")
    assert con.execute("SELECT wallet FROM economy").fetchone()[0] == wallet_after
    con.close()


def test_two_champion_claims_pay_once(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    for badge in ("lorelei_suprema", "bruno_supremo", "agatha_suprema", "lance_supremo"):
        con.execute(
            "INSERT INTO user_gym_badges (guild_id, user_id, badge_id, beaten_at) VALUES ('g', '7', ?, 1)",
            (badge,),
        )
    con.commit()
    con.close()
    errors = []

    def _claim():
        local = sqlite3.connect(path, timeout=10)
        try:
            finish_league(local, "g", "7", now_ms=50)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            local.close()

    threads = [threading.Thread(target=_claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert _wallet(path) == 10_000_000


def test_idle_claim_cannot_be_repeated_for_the_same_window(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    con.execute(
        """INSERT INTO idle_rpg_players
           (guild_id, user_id, hero_name, hero_class, level, xp, floor, max_floor, ascensions,
            astral_shards, arcane_dust, equipment, last_claim_at, created_at)
           VALUES ('g', '7', 'Héroe', 'paladin', 1, 0, 1, 1, 0, 0, 0, '{}', 0, 0)"""
    )
    con.commit()
    first = claim(con, "g", "7", now_ms=3_600_000)
    assert first["coins"] == 75
    with pytest.raises(IdleError):
        claim(con, "g", "7", now_ms=3_600_000)
    assert con.execute("SELECT wallet FROM economy").fetchone()[0] == 75
    con.close()


def test_rpg_battle_credits_the_stated_range_once(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 0, '{}')")
    con.commit()
    con.execute(
        """INSERT INTO rpg_players
           (guild_id, user_id, class, level, xp, hp, max_hp, attack, defense, speed, potions,
            wins, losses, dungeon_floor, created_at, updated_at, last_battle_at, last_dungeon_at)
           VALUES ('g', '7', 'guerrero', 1, 0, 500, 500, 500, 50, 9, 1, 0, 0, 1, 1, 1, 0, 0)"""
    )
    con.commit()
    result = battle(con, "g", "7", rng=random.Random(2))
    assert result["won"] is True
    assert 15 <= result["coins"] <= 35
    assert con.execute("SELECT COUNT(*) FROM economy_transactions WHERE source LIKE 'RPG %'").fetchone()[0] == 1
    con.close()


def test_neko_skips_a_rate_limited_provider_and_keeps_order():
    con = sqlite3.connect(":memory:")
    ensure_runtime_schema(con)
    calls = []

    def boom():
        calls.append("local")
        raise RateLimit()

    def fine():
        calls.append("groq")
        return "hola"

    result = answer(
        con,
        4,
        [("local", "ollama", boom), ("groq", "llama", fine)],
    )
    assert result["provider"] == "groq"
    assert calls == ["local", "groq"]
    assert PROVIDER_ORDER[0] == "local"
    memory = con.execute("SELECT turn_count, last_provider FROM ticket_ai_memory").fetchone()
    assert (memory[0], memory[1]) == (1, "groq")


def test_backup_restore_does_not_duplicate_cases(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute(
        """INSERT INTO cases (guild_id, case_id, type, user_id, moderator_id, reason, created_at)
           VALUES ('g', 3, 'warn', '7', '1', 'prueba', 10)"""
    )
    con.commit()
    blob = create_backup(con, "g", "1", {"roles": [{"id": "9", "name": "Staff"}], "channels": []})
    con.execute("DELETE FROM cases")
    con.commit()
    assert restore_backup(con, blob)["cases"] == 1
    assert restore_backup(con, blob)["restored"] is False
    assert con.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 1
    con.close()


def test_bet_and_hangman_settle_once(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 100, '{}')")
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '8', 100, '{}')")
    con.commit()
    open_bet(con, "g", "game-1", "7", "8", 40)
    settle_bet(con, "g", "game-1", "7", "8", 40, "7")
    with pytest.raises(MinigameError):
        settle_bet(con, "g", "game-1", "7", "8", 40, "7")
    assert con.execute("SELECT wallet FROM economy WHERE user_id='7'").fetchone()[0] == 140
    assert con.execute("SELECT wallet FROM economy WHERE user_id='8'").fetchone()[0] == 60
    pay_hangman(con, "g", "word-1", "7", 500)
    with pytest.raises(MinigameError):
        pay_hangman(con, "g", "word-1", "7", 500)
    assert con.execute("SELECT wallet FROM economy WHERE user_id='7'").fetchone()[0] == 640
    con.close()


def test_open_casino_tables_refund_once(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 100, '{}')")
    con.commit()
    floor = CasinoFloor()
    floor.open_table("roulette")
    floor.place("roulette", "g", "7", 30, con)
    assert con.execute("SELECT wallet FROM economy").fetchone()[0] == 70
    assert floor.refund_open_tables(con) == 30
    assert floor.refund_open_tables(con) == 0
    assert con.execute("SELECT wallet FROM economy").fetchone()[0] == 100
    con.close()


def test_commands_call_the_engines(tmp_path: Path):
    path = tmp_path / "t.db"
    con = _db(path)
    con.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES ('g', '7', 100, ?)", (json.dumps({"pokeball": 2}),))
    con.execute(
        """INSERT INTO user_pets (guild_id, user_id, pet_type, name, level, created_at, is_active)
           VALUES ('g', '7', 'snubbull', 'Snubbull', 23, 1, 1)"""
    )
    con.commit()
    con.close()
    from cogs.nexo_extra import NexoExtra
    from cogs.nexo_pokemon import NexoPokemon

    bot = _bot(path)
    pokemon = NexoPokemon(bot)
    extra = NexoExtra(bot)
    interaction = _interaction()
    pet_id = sqlite3.connect(path).execute("SELECT id FROM user_pets").fetchone()[0]

    asyncio.run(pokemon.evolucionar.callback(pokemon, interaction, pet_id, None))
    assert "granbull" in interaction.response.messages[-1]
    asyncio.run(pokemon.gimnasio.callback(pokemon, interaction, "brock", pet_id))
    assert "Brock" in interaction.response.messages[-1] or "brock" in interaction.response.messages[-1]
    ready = sqlite3.connect(path)
    ready.execute(
        """INSERT INTO pokemon_raids
           (guild_id, raid_id, boss_species_id, boss_name, max_hp, current_hp, level, reward_coins, status, started_at, expires_at)
           VALUES ('g', 'raid-cmd', 'mewtwo', 'Mewtwo', 50, 50, 70, 800000, 'active', 1, 9000000000000)"""
    )
    ready.execute(
        """INSERT INTO idle_rpg_players
           (guild_id, user_id, hero_name, hero_class, level, xp, floor, max_floor, ascensions,
            astral_shards, arcane_dust, equipment, last_claim_at, created_at)
           VALUES ('g', '7', 'Héroe', 'paladin', 1, 0, 1, 1, 0, 0, 0, '{}', 0, 0)"""
    )
    ready.execute(
        """INSERT OR IGNORE INTO rpg_players
           (guild_id, user_id, class, level, xp, hp, max_hp, attack, defense, speed, potions,
            wins, losses, dungeon_floor, created_at, updated_at, last_battle_at, last_dungeon_at)
           VALUES ('g', '7', 'guerrero', 1, 0, 500, 500, 500, 50, 9, 1, 0, 0, 1, 1, 1, 0, 0)"""
    )
    ready.commit()
    ready.close()
    asyncio.run(pokemon.incursion.callback(pokemon, interaction, pet_id))
    assert "Daño" in interaction.response.messages[-1]
    asyncio.run(extra.reclamar.callback(extra, interaction))
    assert "Idle:" in interaction.response.messages[-1]
    asyncio.run(extra.batalla.callback(extra, interaction))
    assert "Monedas" in interaction.response.messages[-1]
    asyncio.run(extra.memoria.callback(extra, interaction, 3))
    assert "Ticket 3" in interaction.response.messages[-1]
    asyncio.run(extra.crear.callback(extra, interaction))
    assert "Copia generada" in interaction.response.messages[-1]

    ready = sqlite3.connect(path)
    for badge in ("lorelei_suprema", "bruno_supremo", "agatha_suprema", "lance_supremo"):
        ready.execute(
            "INSERT OR IGNORE INTO user_gym_badges (guild_id, user_id, badge_id, beaten_at) VALUES ('g', '7', ?, 1)",
            (badge,),
        )
    ready.commit()
    ready.close()
    before_league = _wallet(path)
    asyncio.run(pokemon.liga.callback(pokemon, interaction))
    asyncio.run(pokemon.liga.callback(pokemon, interaction))
    assert _wallet(path) == before_league + 10_000_000
    assert "ya estaba cobrado" in interaction.response.messages[-1]

    before_hangman = _wallet(path)
    asyncio.run(extra.cobrar.callback(extra, interaction, "partida-9", 500))
    asyncio.run(extra.cobrar.callback(extra, interaction, "partida-9", 500))
    assert _wallet(path) == before_hangman + 500
    assert "ya está liquidada" in interaction.response.messages[-1]

    asyncio.run(pokemon.capturar.callback(pokemon, interaction, "kanto", "pokeball"))
    assert interaction.response.messages[-1]


def test_nexocoin_stays_on_its_guild_and_nexo_keeps_its_look():
    from utils.nexo_brand import for_guild
    from utils.nexo_domain import DomainError, domains_are_separate, require_nexocoin_guild

    assert domains_are_separate()
    os.environ.pop("NEXO_ECONOMY_OPEN", None)
    try:
        assert require_nexocoin_guild("1394312233810395146") == "1394312233810395146"
        with pytest.raises(DomainError):
            require_nexocoin_guild("999000111")
    finally:
        os.environ["NEXO_ECONOMY_OPEN"] = "1"
    nexo = for_guild("1394312233810395146")
    other = for_guild("999000111")
    assert nexo.name == "Nexo" and nexo.footer.startswith("Nexo")
    assert nexo.welcome and nexo.welcome.exists()
    assert nexo.font and nexo.font.exists()
    assert other.name == "Dabot" and other.nickname is None
    assert nexo.color != other.color


def test_neko_stays_silent_after_staff_claims_the_ticket():
    from utils.nexo_neko import reply_to_ticket

    con = sqlite3.connect(":memory:")
    ensure_runtime_schema(con)
    silent = reply_to_ticket(
        con,
        {"id": 1, "ai_enabled": 0, "opener_id": "7", "claimed_by": "9"},
        "7",
        [("local", "ollama", lambda: "no")],
    )
    assert silent is None


def test_connect_four_board_detects_a_win():
    from utils.nexo_minigames import ConnectFour

    game = ConnectFour()
    for column in (0, 1, 0, 1, 0, 1, 0):
        game.drop(column)
    assert game.winner_id == 1
    assert "X" in game.render()


def test_enabled_command_names_do_not_collide_with_dabot():
    import re

    dabot = set()
    ours = set()
    group = re.compile(r"app_commands\.Group\(\s*name=\"([^\"]+)\"")
    top = re.compile(r"@app_commands\.command\(\s*name=\"([^\"]+)\"")
    for path in (ROOT / "cogs").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        names = set(group.findall(text)) | set(top.findall(text))
        if path.name.startswith("nexo_"):
            ours |= names
        else:
            dabot |= names
    assert ours.isdisjoint(dabot)
    assert "rpg" not in ours
    assert "nexo-rpg" in ours
