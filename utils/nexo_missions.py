"""Mission claims.

Nexo pays a mission when progress reaches the goal. The claim here is a single
conditional update: a second call cannot pay the reward again.
"""

from __future__ import annotations

import sqlite3

from utils.nexo_ledger import add_wallet


class MissionError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def claim_mission(con: sqlite3.Connection, guild_id: str, user_id: str, mission_id: int) -> dict:
    con.execute("BEGIN IMMEDIATE")
    try:
        con.row_factory = sqlite3.Row
        mission = con.execute(
            "SELECT * FROM missions WHERE id = ? AND guild_id = ?",
            (int(mission_id), str(guild_id)),
        ).fetchone()
        if mission is None or not int(mission["active"]):
            raise MissionError("Esa misión no existe o ya cerró.")
        progress = con.execute(
            "SELECT progress, claimed FROM mission_progress WHERE mission_id = ? AND user_id = ?",
            (int(mission_id), str(user_id)),
        ).fetchone()
        if progress is None or int(progress["progress"]) < int(mission["goal"]):
            have = 0 if progress is None else int(progress["progress"])
            raise MissionError(f"Aún no: progreso actual {have}/{int(mission['goal'])}.")
        if int(progress["claimed"]):
            raise MissionError("Esta misión ya fue cobrada.")
        claimed = con.execute(
            """UPDATE mission_progress
               SET claimed = 1
               WHERE mission_id = ? AND user_id = ? AND claimed = 0 AND progress >= ?""",
            (int(mission_id), str(user_id), int(mission["goal"])),
        )
        if claimed.rowcount != 1:
            raise MissionError("Esta misión ya fue cobrada.")
        reward = int(mission["reward"] or 0)
        if reward > 0:
            add_wallet(con, guild_id, user_id, reward, f"Recompensa de misión: {mission['title']}")
        con.execute("COMMIT")
        return {"reward": reward, "title": mission["title"]}
    except Exception:
        con.execute("ROLLBACK")
        raise
