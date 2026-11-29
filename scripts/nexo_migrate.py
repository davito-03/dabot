#!/usr/bin/env python3
"""Idempotent copy of Nexo's SQLite data into a Dabot database.

The script never opens the live production files for writing. Those paths are
refused even if a flag is passed. Take a snapshot with the SQLite backup API,
restore it somewhere else, then run `dry-run` and `apply` against that copy.

What it preserves
- Guild ids are copied as stored. Accounts from different guilds are not merged
  and balances are never added together.
- Rows that already exist with the same primary key and the same values are
  skipped. A second run does not credit balances, pets or rewards again.
- If the same primary key exists with different user-owned values, the
  destination row is left untouched and the case is written to
  `nexo_import_conflicts`.
- The only deliberate overwrite is the shared market quote book (`asset_prices`)
  when the destination has no portfolio holders. Those rows are prices, not
  balances. Nexo is the book the imported portfolios were marked against.

Tables whose columns or types cannot be aligned are loaded into `nexo_<table>`
so Dabot's own tickets, giveaways and polls stay intact.

Usage
  python3 scripts/nexo_migrate.py snapshot --src PATH --dest PATH
  python3 scripts/nexo_migrate.py dry-run --source NEXO --dest DABOT --report out.json
  python3 scripts/nexo_migrate.py apply --source NEXO --dest DABOT --report out.json
  python3 scripts/nexo_migrate.py validate --source NEXO --dest DABOT --report out.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

PROTECTED = {
    Path("/opt/dabot/data/dabot.db").resolve(),
    Path("/opt/dabot/dabot.db").resolve(),
    Path("/opt/nexo/data/nexo.db").resolve(),
}

SKIP_TABLES = {
    "nexo_import_map",
    "nexo_import_conflicts",
    "nexo_import_runs",
}

MARKET_TABLE = "asset_prices"


def refuse_write(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    if resolved in PROTECTED:
        raise SystemExit(f"refusing to write protected database: {resolved}")
    return resolved


def connect(path: str | Path, *, write: bool) -> sqlite3.Connection:
    if write:
        refuse_write(path)
        con = sqlite3.connect(str(path), timeout=60)
        con.execute("PRAGMA busy_timeout=8000")
        con.execute("PRAGMA foreign_keys=OFF")
    else:
        con = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def snapshot(src: str, dest: str) -> dict:
    """Consistent copy of a live WAL database. Does not checkpoint the source."""
    dest_path = refuse_write(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        raise SystemExit(f"snapshot destination already exists: {dest_path}")
    source = sqlite3.connect(f"file:{Path(src).resolve()}?mode=ro", uri=True)
    target = sqlite3.connect(str(dest_path))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return {"src": str(Path(src).resolve()), "dest": str(dest_path), "bytes": dest_path.stat().st_size}


def norm_type(decl: str | None) -> str:
    text = (decl or "").upper().strip()
    if text in {"INT", "INTEGER", "BIGINT", "BOOL", "BOOLEAN"}:
        return "INTEGER"
    if text in {"REAL", "DOUBLE", "FLOAT", "NUMERIC"}:
        return "REAL"
    return text or "BLOB"


def columns(con: sqlite3.Connection, table: str) -> list[dict]:
    rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [
        {
            "name": r[1],
            "type": r[2] or "",
            "norm": norm_type(r[2]),
            "notnull": int(r[3] or 0),
            "default": r[4],
            "pk": int(r[5] or 0),
        }
        for r in rows
    ]


def table_names(con: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if r[0] not in SKIP_TABLES and not str(r[0]).startswith("nexo_import_")
    ]


def pk_names(cols: list[dict]) -> list[str]:
    ranked = [c for c in cols if c["pk"]]
    ranked.sort(key=lambda c: c["pk"])
    return [c["name"] for c in ranked]


def create_sql(con: sqlite3.Connection, name: str) -> str | None:
    row = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return None if row is None else row[0]


def rewrite_table_sql(sql: str, old: str, new: str) -> str:
    pattern = rf'(CREATE TABLE(?: IF NOT EXISTS)?\s+)"?{re.escape(old)}"?'
    return re.sub(pattern, rf'\1"{new}"', sql, count=1, flags=re.IGNORECASE)


def ensure_bookkeeping(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS nexo_import_map (
            source_table TEXT NOT NULL,
            source_pk TEXT NOT NULL,
            dest_table TEXT NOT NULL,
            dest_pk TEXT NOT NULL,
            row_hash TEXT NOT NULL,
            action TEXT NOT NULL,
            imported_at INTEGER NOT NULL,
            PRIMARY KEY (source_table, source_pk)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS nexo_import_conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_table TEXT NOT NULL,
            source_pk TEXT NOT NULL,
            dest_table TEXT NOT NULL,
            reason TEXT NOT NULL,
            source_hash TEXT,
            dest_hash TEXT,
            created_at INTEGER NOT NULL
        )"""
    )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_nexo_import_conflicts_pk
           ON nexo_import_conflicts(source_table, source_pk)"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS nexo_import_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mode TEXT NOT NULL,
            started_at INTEGER NOT NULL,
            finished_at INTEGER,
            summary TEXT
        )"""
    )


def classify(source: sqlite3.Connection, dest: sqlite3.Connection) -> list[dict]:
    src_tables = set(table_names(source))
    dst_tables = set(table_names(dest))
    plans = []
    for name in sorted(src_tables):
        src_cols = columns(source, name)
        if name not in dst_tables:
            plans.append({"table": name, "dest": name, "mode": "create", "src_cols": src_cols})
            continue
        dst_cols = columns(dest, name)
        src_by = {c["name"]: c for c in src_cols}
        dst_by = {c["name"]: c for c in dst_cols}
        shared = [c for c in src_cols if c["name"] in dst_by]
        type_clash = [c["name"] for c in shared if c["norm"] != dst_by[c["name"]]["norm"]]
        missing = [c for c in src_cols if c["name"] not in dst_by]
        pk = pk_names(src_cols)
        dest_pk = pk_names(dst_cols)
        if type_clash or pk != dest_pk:
            plans.append(
                {
                    "table": name,
                    "dest": f"nexo_{name}",
                    "mode": "shadow",
                    "reason": "type_or_pk_mismatch",
                    "detail": {"type_clash": type_clash, "src_pk": pk, "dst_pk": dest_pk},
                    "src_cols": src_cols,
                }
            )
            continue
        addable = []
        for col in missing:
            if col["pk"]:
                plans.append(
                    {
                        "table": name,
                        "dest": f"nexo_{name}",
                        "mode": "shadow",
                        "reason": "pk_column_missing",
                        "src_cols": src_cols,
                    }
                )
                break
            addable.append(col)
        else:
            plans.append(
                {
                    "table": name,
                    "dest": name,
                    "mode": "align",
                    "add": addable,
                    "src_cols": src_cols,
                    "shared": [c["name"] for c in shared],
                }
            )
    return plans


def _default_sql(col: dict) -> str:
    if col["default"] is not None:
        return str(col["default"])
    if col["norm"] == "INTEGER":
        return "0"
    if col["norm"] == "REAL":
        return "0"
    if col["norm"] == "TEXT":
        return "''"
    return "NULL"


def align_destination(dest: sqlite3.Connection, source: sqlite3.Connection, plan: dict) -> None:
    name = plan["table"]
    sql = create_sql(source, name)
    if sql is None:
        raise SystemExit(f"missing CREATE SQL for {name}")
    if plan["mode"] == "create":
        dest.execute(sql)
        _copy_indexes(source, dest, name, name)
        return
    if plan["mode"] == "shadow":
        dest_name = plan["dest"]
        if dest_name not in set(table_names(dest)):
            dest.execute(rewrite_table_sql(sql, name, dest_name))
            _copy_indexes(source, dest, name, dest_name)
        return
    for col in plan.get("add") or []:
        dest.execute(
            f'ALTER TABLE "{name}" ADD COLUMN "{col["name"]}" {col["type"] or col["norm"]} DEFAULT {_default_sql(col)}'
        )


def _copy_indexes(source: sqlite3.Connection, dest: sqlite3.Connection, old: str, new: str) -> None:
    rows = source.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
        (old,),
    ).fetchall()
    for idx_name, sql in rows:
        if not sql:
            continue
        rewritten = sql.replace(f'"{old}"', f'"{new}"').replace(f" {old} ", f" {new} ")
        if old != new:
            rewritten = re.sub(
                rf"\b{re.escape(idx_name)}\b",
                f"nexo_{idx_name}"[:60],
                rewritten,
                count=1,
            )
        try:
            dest.execute(rewritten)
        except sqlite3.OperationalError:
            continue


def _pk_text(row: sqlite3.Row, pk: list[str], rowid: int | None) -> str:
    if pk:
        return "|".join("" if row[name] is None else str(row[name]) for name in pk)
    return f"rowid:{rowid}"


def _hash_row(row: sqlite3.Row, names: list[str]) -> str:
    payload = []
    for name in names:
        value = row[name]
        if isinstance(value, bytes):
            payload.append({"c": name, "b": value.hex()})
        else:
            payload.append({"c": name, "v": value})
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mapped_row(con: sqlite3.Connection, source_table: str, source_pk: str) -> sqlite3.Row | None:
    if not _table_exists(con, "nexo_import_map"):
        return None
    return con.execute(
        "SELECT dest_pk, row_hash, action FROM nexo_import_map WHERE source_table = ? AND source_pk = ?",
        (source_table, source_pk),
    ).fetchone()


def _fetch_by_pk(con: sqlite3.Connection, table: str, pk: list[str], row: sqlite3.Row) -> sqlite3.Row | None:
    if not pk:
        return None
    where = " AND ".join(f'"{name}" = ?' for name in pk)
    values = [row[name] for name in pk]
    return con.execute(f'SELECT * FROM "{table}" WHERE {where}', values).fetchone()


def _holders(con: sqlite3.Connection) -> int:
    try:
        return int(con.execute("SELECT COUNT(*) FROM user_portfolio").fetchone()[0])
    except sqlite3.OperationalError:
        return 0


def apply_plan(source: sqlite3.Connection, dest: sqlite3.Connection, plans: list[dict], *, write: bool) -> dict:
    summary = {
        "tables": [],
        "inserted": 0,
        "skipped": 0,
        "updated_quotes": 0,
        "conflicts": 0,
        "created_tables": [],
        "shadow_tables": [],
        "added_columns": [],
    }
    holders = _holders(dest) if write or _table_exists(dest, "user_portfolio") else 0
    adopt_market = holders == 0
    summary["adopt_market_quotes"] = adopt_market
    summary["destination_portfolio_rows"] = holders
    now = int(time.time() * 1000)
    for plan in plans:
        src_name = plan["table"]
        dst_name = plan["dest"]
        src_cols = columns(source, src_name)
        pk = pk_names(src_cols)
        if write:
            before = set(table_names(dest))
            align_destination(dest, source, plan)
            after = set(table_names(dest))
            if dst_name not in before and dst_name in after:
                if plan["mode"] == "shadow":
                    summary["shadow_tables"].append(dst_name)
                else:
                    summary["created_tables"].append(dst_name)
            for col in plan.get("add") or []:
                summary["added_columns"].append(f"{dst_name}.{col['name']}")
            dest.commit()
        else:
            if plan["mode"] == "create":
                summary["created_tables"].append(dst_name)
            elif plan["mode"] == "shadow":
                summary["shadow_tables"].append(dst_name)
            for col in plan.get("add") or []:
                summary["added_columns"].append(f"{dst_name}.{col['name']}")
        dst_cols = columns(dest, dst_name) if write or _table_exists(dest, dst_name) else src_cols
        dst_names = {c["name"] for c in dst_cols} if dst_cols else {c["name"] for c in src_cols}
        insert_names = [c["name"] for c in src_cols if c["name"] in dst_names]
        hash_names = list(insert_names)
        stat = {"table": src_name, "dest": dst_name, "mode": plan["mode"], "inserted": 0, "skipped": 0, "conflicts": 0, "updated_quotes": 0}
        query = f'SELECT rowid AS _nexo_rowid, * FROM "{src_name}"'
        try:
            cursor = source.execute(query)
        except sqlite3.OperationalError:
            cursor = source.execute(f'SELECT * FROM "{src_name}"')
        surrogate = _is_surrogate(src_cols, pk)
        for row in cursor:
            rowid = row["_nexo_rowid"] if "_nexo_rowid" in row.keys() else None
            source_pk = _pk_text(row, pk, rowid)
            source_hash = _hash_row(row, hash_names)
            mapped = _mapped_row(dest, src_name, source_pk)
            existing = None
            if mapped is None and pk and _table_exists(dest, dst_name):
                existing = _fetch_by_pk(dest, dst_name, pk, row)
            action = "insert"
            if mapped is not None and mapped["row_hash"] == source_hash:
                action = "skip"
            elif mapped is not None:
                action = "conflict"
            elif existing is not None:
                dest_hash = _hash_row(existing, [n for n in hash_names if n in existing.keys()])
                if dest_hash == source_hash:
                    action = "skip"
                elif src_name == MARKET_TABLE and adopt_market and plan["mode"] == "align":
                    action = "quote"
                elif surrogate:
                    action = "remap"
                else:
                    action = "conflict"
            if action == "insert":
                stat["inserted"] += 1
                summary["inserted"] += 1
            elif action == "skip":
                stat["skipped"] += 1
                summary["skipped"] += 1
            elif action == "quote":
                stat["updated_quotes"] += 1
                summary["updated_quotes"] += 1
            elif action == "remap":
                stat["inserted"] += 1
                summary["inserted"] += 1
            else:
                stat["conflicts"] += 1
                summary["conflicts"] += 1
            if not write:
                continue
            if action == "skip":
                _remember(dest, src_name, source_pk, dst_name, source_pk, source_hash, "skip", now)
                continue
            if action == "conflict":
                _conflict(dest, src_name, source_pk, dst_name, "primary key exists with different values", source_hash, now)
                continue
            if action == "quote":
                assignments = ", ".join(f'"{name}" = ?' for name in insert_names if name not in pk)
                where = " AND ".join(f'"{name}" = ?' for name in pk)
                params = [row[name] for name in insert_names if name not in pk] + [row[name] for name in pk]
                if assignments:
                    dest.execute(f'UPDATE "{dst_name}" SET {assignments} WHERE {where}', params)
                _remember(dest, src_name, source_pk, dst_name, source_pk, source_hash, "market_quote", now)
                continue
            names = [name for name in insert_names if not (action == "remap" and name == "id")]
            col_sql = ", ".join(f'"{name}"' for name in names)
            marks = ", ".join("?" for _ in names)
            cur = dest.execute(
                f'INSERT INTO "{dst_name}" ({col_sql}) VALUES ({marks})',
                [row[name] for name in names],
            )
            dest_pk = source_pk if action == "insert" else f"id:{cur.lastrowid}"
            _remember(dest, src_name, source_pk, dst_name, dest_pk, source_hash, action, now)
        if write:
            _fix_sequence(dest, dst_name)
            dest.commit()
        summary["tables"].append({k: stat[k] for k in ("table", "dest", "mode", "inserted", "skipped", "conflicts", "updated_quotes")})
        print(
            f"{src_name} -> {dst_name} [{plan['mode']}] "
            f"insert={stat['inserted']} skip={stat['skipped']} quote={stat['updated_quotes']} conflict={stat['conflicts']}",
            flush=True,
        )
    return summary


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


def _remember(con, source_table, source_pk, dest_table, dest_pk, row_hash, action, now) -> None:
    con.execute(
        """INSERT INTO nexo_import_map (source_table, source_pk, dest_table, dest_pk, row_hash, action, imported_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(source_table, source_pk) DO UPDATE SET
             row_hash = excluded.row_hash,
             action = excluded.action,
             imported_at = excluded.imported_at""",
        (source_table, source_pk, dest_table, dest_pk, row_hash, action, now),
    )


def _conflict(con, source_table, source_pk, dest_table, reason, source_hash, now) -> None:
    con.execute(
        """INSERT INTO nexo_import_conflicts (source_table, source_pk, dest_table, reason, source_hash, created_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(source_table, source_pk) DO NOTHING""",
        (source_table, source_pk, dest_table, reason, source_hash, now),
    )


def _is_surrogate(cols: list[dict], pk: list[str]) -> bool:
    return pk == ["id"] and any(c["name"] == "id" and c["pk"] == 1 and c["norm"] == "INTEGER" for c in cols)


def _fix_sequence(con: sqlite3.Connection, table: str) -> None:
    cols = columns(con, table)
    pk = [c for c in cols if c["pk"] == 1 and c["norm"] == "INTEGER"]
    if len(pk) != 1:
        return
    name = pk[0]["name"]
    try:
        max_id = con.execute(f'SELECT MAX("{name}") FROM "{table}"').fetchone()[0]
    except sqlite3.OperationalError:
        return
    if max_id is None:
        return
    try:
        row = con.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    except sqlite3.OperationalError:
        return
    if row is None:
        con.execute("INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)", (table, int(max_id)))
    elif int(row[0] or 0) < int(max_id):
        con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (int(max_id), table))


def economy_report(source: sqlite3.Connection, dest: sqlite3.Connection) -> dict:
    report: dict = {"guilds": {}, "destination_only_economy_guilds": [], "notes": []}
    if not _table_exists(source, "economy"):
        return report
    src_guilds = [r[0] for r in source.execute("SELECT DISTINCT guild_id FROM economy")]
    for guild in src_guilds:
        src_sums = source.execute(
            "SELECT COUNT(*), COALESCE(SUM(wallet),0), COALESCE(SUM(bank),0) FROM economy WHERE guild_id = ?",
            (guild,),
        ).fetchone()
        dst_table = "economy" if _table_exists(dest, "economy") else None
        dst_sums = (0, 0, 0)
        if dst_table:
            dst_sums = dest.execute(
                "SELECT COUNT(*), COALESCE(SUM(wallet),0), COALESCE(SUM(bank),0) FROM economy WHERE guild_id = ?",
                (guild,),
            ).fetchone()
        tx_src = source.execute(
            "SELECT COUNT(*), COALESCE(SUM(net_delta),0) FROM economy_transactions WHERE guild_id = ?",
            (guild,),
        ).fetchone()
        tx_dst = (0, 0)
        if _table_exists(dest, "economy_transactions"):
            tx_dst = dest.execute(
                "SELECT COUNT(*), COALESCE(SUM(net_delta),0) FROM economy_transactions WHERE guild_id = ?",
                (guild,),
            ).fetchone()
        pets = source.execute(
            "SELECT COUNT(*), COUNT(DISTINCT user_id) FROM user_pets WHERE guild_id = ?",
            (guild,),
        ).fetchone() if _table_exists(source, "user_pets") else (0, 0)
        pets_dst = (0, 0)
        if _table_exists(dest, "user_pets"):
            pets_dst = dest.execute(
                "SELECT COUNT(*), COUNT(DISTINCT user_id) FROM user_pets WHERE guild_id = ?",
                (guild,),
            ).fetchone()
        open_margin = source.execute(
            "SELECT COUNT(*), COALESCE(SUM(margin),0) FROM trading_futures_positions WHERE guild_id = ? AND status = 'open'",
            (guild,),
        ).fetchone() if _table_exists(source, "trading_futures_positions") else (0, 0)
        locked = source.execute(
            "SELECT COUNT(*), COALESCE(SUM(locked_coins),0) FROM trading_orders WHERE guild_id = ? AND status = 'pending'",
            (guild,),
        ).fetchone() if _table_exists(source, "trading_orders") else (0, 0)
        report["guilds"][str(guild)] = {
            "economy_rows_source": src_sums[0],
            "economy_rows_dest": dst_sums[0],
            "wallet_source": src_sums[1],
            "wallet_dest": dst_sums[1],
            "bank_source": src_sums[2],
            "bank_dest": dst_sums[2],
            "transactions_source": tx_src[0],
            "transactions_dest": tx_dst[0],
            "net_delta_source": tx_src[1],
            "net_delta_dest": tx_dst[1],
            "pets_source": pets[0],
            "pets_dest": pets_dst[0],
            "pet_owners_source": pets[1],
            "pet_owners_dest": pets_dst[1],
            "open_futures_source": open_margin[0],
            "open_futures_margin_source": open_margin[1],
            "pending_orders_source": locked[0],
            "pending_locked_coins_source": locked[1],
        }
    if _table_exists(dest, "economy"):
        src_set = set(str(g) for g in src_guilds)
        for guild, count, wallet, bank in dest.execute(
            "SELECT guild_id, COUNT(*), COALESCE(SUM(wallet),0), COALESCE(SUM(bank),0) FROM economy GROUP BY guild_id"
        ):
            if str(guild) not in src_set:
                report["destination_only_economy_guilds"].append(
                    {"guild_id": str(guild), "rows": count, "wallet": wallet, "bank": bank}
                )
    report["notes"].append(
        "Los saldos de Nexo y de Dabot no se suman. Cada fila sigue identificada por (guild_id, user_id)."
    )
    report["notes"].append(
        "Las cotizaciones de asset_prices se actualizan solo si el destino no tiene carteras. No son saldos de usuario."
    )
    return report


def relationship_checks(dest: sqlite3.Connection) -> dict:
    checks = {}
    if _table_exists(dest, "user_pets"):
        checks["pets_without_owner"] = dest.execute(
            "SELECT COUNT(*) FROM user_pets WHERE user_id IS NULL OR user_id = ''"
        ).fetchone()[0]
        checks["pets"] = dest.execute("SELECT COUNT(*) FROM user_pets").fetchone()[0]
    if _table_exists(dest, "gang_members") and _table_exists(dest, "gangs"):
        checks["gang_members_without_gang"] = dest.execute(
            """SELECT COUNT(*) FROM gang_members m
               LEFT JOIN gangs g ON g.id = m.gang_id
               WHERE g.id IS NULL"""
        ).fetchone()[0]
    if _table_exists(dest, "mission_progress") and _table_exists(dest, "missions"):
        checks["progress_without_mission"] = dest.execute(
            """SELECT COUNT(*) FROM mission_progress p
               LEFT JOIN missions m ON m.id = p.mission_id
               WHERE m.id IS NULL"""
        ).fetchone()[0]
    if _table_exists(dest, "economy_redistributions"):
        checks["redistributions"] = dest.execute("SELECT COUNT(*) FROM economy_redistributions").fetchone()[0]
    if _table_exists(dest, "nexo_import_conflicts"):
        checks["conflicts"] = dest.execute("SELECT COUNT(*) FROM nexo_import_conflicts").fetchone()[0]
    return checks


def copy_tree(src: str, dest: str) -> dict:
    src_path = Path(src).resolve()
    dest_path = Path(dest).resolve()
    blocked = [Path("/opt/dabot").resolve(), Path("/opt/nexo").resolve()]
    if any(dest_path == root or root in dest_path.parents for root in blocked):
        raise SystemExit(f"refusing to copy files into {dest_path}")
    if not src_path.exists():
        return {"copied": 0, "bytes": 0, "missing": str(src_path)}
    files = 0
    total = 0
    for root, _dirs, names in os.walk(src_path):
        for name in names:
            origin = Path(root) / name
            relative = origin.relative_to(src_path)
            target = dest_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size == origin.stat().st_size:
                files += 1
                total += origin.stat().st_size
                continue
            shutil.copy2(origin, target)
            files += 1
            total += origin.stat().st_size
    return {"copied": files, "bytes": total, "dest": str(dest_path)}


def write_report(path: str | None, payload: dict) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"report {target}", flush=True)


def cmd_snapshot(args: argparse.Namespace) -> None:
    info = snapshot(args.src, args.dest)
    print(json.dumps(info))


def cmd_dry_or_apply(args: argparse.Namespace, *, write: bool) -> None:
    source = connect(args.source, write=False)
    dest = connect(args.dest, write=write)
    try:
        if write:
            ensure_bookkeeping(dest)
            dest.commit()
        plans = classify(source, dest)
        summary = apply_plan(source, dest, plans, write=write)
        summary["economy"] = economy_report(source, dest if write or True else dest)
        summary["relationships"] = relationship_checks(dest) if write else {}
        summary["mode"] = "apply" if write else "dry-run"
        summary["source"] = str(Path(args.source).resolve())
        summary["dest"] = str(Path(args.dest).resolve())
        if args.files_from and args.files_to and write:
            summary["files"] = copy_tree(args.files_from, args.files_to)
        elif args.files_from and not write:
            root = Path(args.files_from)
            count = 0
            total = 0
            if root.exists():
                for dirpath, _dirs, names in os.walk(root):
                    for name in names:
                        count += 1
                        total += (Path(dirpath) / name).stat().st_size
            summary["files_preview"] = {"files": count, "bytes": total}
        if write:
            dest.execute(
                "INSERT INTO nexo_import_runs(mode, started_at, finished_at, summary) VALUES (?, ?, ?, ?)",
                ("apply", int(time.time() * 1000), int(time.time() * 1000), json.dumps({"inserted": summary["inserted"], "conflicts": summary["conflicts"]})),
            )
            dest.commit()
        write_report(args.report, summary)
        print(
            f"mode={summary['mode']} inserted={summary['inserted']} skipped={summary['skipped']} "
            f"quotes={summary['updated_quotes']} conflicts={summary['conflicts']} "
            f"new_tables={len(summary['created_tables'])} shadow={len(summary['shadow_tables'])}"
        )
    finally:
        source.close()
        dest.close()


def cmd_validate(args: argparse.Namespace) -> None:
    source = connect(args.source, write=False)
    dest = connect(args.dest, write=False)
    try:
        report = {
            "economy": economy_report(source, dest),
            "relationships": relationship_checks(dest),
            "mismatches": [],
        }
        for guild, info in report["economy"]["guilds"].items():
            for key in ("economy_rows", "wallet", "bank", "transactions", "net_delta", "pets"):
                if info[f"{key}_source"] != info[f"{key}_dest"]:
                    report["mismatches"].append({"guild_id": guild, "field": key, "source": info[f"{key}_source"], "dest": info[f"{key}_dest"]})
        report["ok"] = not report["mismatches"] and report["relationships"].get("pets_without_owner", 0) == 0 and report["relationships"].get("gang_members_without_gang", 0) == 0
        write_report(args.report, report)
        print(json.dumps({"ok": report["ok"], "mismatches": len(report["mismatches"]), "relationships": report["relationships"]}, default=str))
        if not report["ok"]:
            sys.exit(2)
    finally:
        source.close()
        dest.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Migrate Nexo SQLite data into a Dabot database copy")
    sub = parser.add_subparsers(dest="cmd", required=True)

    snap = sub.add_parser("snapshot")
    snap.add_argument("--src", required=True)
    snap.add_argument("--dest", required=True)
    snap.set_defaults(func=cmd_snapshot)

    for name, writer in (("dry-run", False), ("apply", True)):
        cmd = sub.add_parser(name)
        cmd.add_argument("--source", required=True)
        cmd.add_argument("--dest", required=True)
        cmd.add_argument("--report")
        cmd.add_argument("--files-from")
        cmd.add_argument("--files-to")
        cmd.set_defaults(func=lambda args, writer=writer: cmd_dry_or_apply(args, write=writer))

    val = sub.add_parser("validate")
    val.add_argument("--source", required=True)
    val.add_argument("--dest", required=True)
    val.add_argument("--report")
    val.set_defaults(func=cmd_validate)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
