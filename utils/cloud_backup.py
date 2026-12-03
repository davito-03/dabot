"""
Cloud and Google Drive Backup Manager for Dabot.
Handles safe SQLite snapshots, integrity validation, local retention,
and synchronization to Google Drive or external cloud storage.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import logging
import os
import shutil
import sqlite3
from typing import Any, Dict, List

import aiohttp

logger = logging.getLogger("Dabot.CloudBackup")

BACKUP_DIR = "/app/data/backups/auto"
ALT_BACKUP_DIR = "./data/backups/auto"


def get_backup_dir() -> str:
    env_dir = os.environ.get("BACKUP_DIR")
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return env_dir
    path = BACKUP_DIR if os.path.exists("/app/data") else ALT_BACKUP_DIR
    os.makedirs(path, exist_ok=True)
    return path


def verify_sqlite_integrity(db_path: str) -> bool:
    """Check PRAGMA integrity_check on SQLite file."""
    try:
        conn = sqlite3.connect(db_path, timeout=15)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check;")
        res = cur.fetchone()
        conn.close()
        return bool(res and res[0] == "ok")
    except Exception as e:
        logger.error(f"Integrity check failed for {db_path}: {e}")
        return False


def get_db_stats(db_path: str) -> Dict[str, Any]:
    """Retrieve summary stats from SQLite for backup metadata."""
    stats = {"guilds": 0, "users": 0, "infractions": 0, "size_mb": 0.0}
    try:
        size_bytes = os.path.getsize(db_path)
        stats["size_mb"] = round(size_bytes / (1024 * 1024), 2)
        conn = sqlite3.connect(db_path, timeout=10)
        cur = conn.cursor()
        for tbl, key in [("guild_configs", "guilds"), ("users", "users"), ("infractions", "infractions")]:
            try:
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")
                stats[key] = cur.fetchone()[0]
            except Exception:
                pass
        conn.close()
    except Exception as e:
        logger.debug(f"Could not read db stats: {e}")
    return stats


async def upload_to_google_drive(file_path: str, filename: str) -> Dict[str, Any]:
    """
    Upload a backup file to Google Drive.
    Supports:
    1. Direct Google Drive Webhook/API (via GDRIVE_BACKUP_WEBHOOK_URL or GDRIVE_API_TOKEN).
    2. rclone CLI integration if rclone is configured on the host.
    3. Google Drive Service Account JSON if GOOGLE_DRIVE_SERVICE_ACCOUNT is provided.
    """
    gdrive_webhook = os.environ.get("GDRIVE_BACKUP_WEBHOOK_URL") or os.environ.get("BACKUP_WEBHOOK_URL")
    gdrive_folder = os.environ.get("GOOGLE_DRIVE_FOLDER_ID")
    gdrive_sa_file = os.environ.get("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE")

    # 1. Check if rclone is available
    if shutil.which("rclone") and os.environ.get("RCLONE_GDRIVE_REMOTE"):
        remote = os.environ.get("RCLONE_GDRIVE_REMOTE")
        try:
            proc = await asyncio.create_subprocess_exec(
                "rclone", "copy", file_path, f"{remote}:DabotBackups",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode == 0:
                logger.info(f"Backup {filename} successfully uploaded to Google Drive via rclone.")
                return {"success": True, "method": "rclone", "target": f"{remote}:DabotBackups"}
            else:
                logger.warning(f"rclone upload failed: {stderr.decode(errors='ignore')}")
        except Exception as e:
            logger.warning(f"rclone execution error: {e}")

    # 2. Check webhook uploader (e.g. Google Apps Script Webhook or custom receiver)
    if gdrive_webhook:
        try:
            def _read_backup_bytes():
                with open(file_path, "rb") as bf:
                    return bf.read()

            file_bytes = await asyncio.to_thread(_read_backup_bytes)
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
                data = aiohttp.FormData()
                data.add_field(
                    "file",
                    file_bytes,
                    filename=filename,
                    content_type="application/x-sqlite3"
                )
                data.add_field("source", "Dabot SQLite Automated Backup")
                data.add_field("timestamp", datetime.datetime.utcnow().isoformat())
                async with session.post(gdrive_webhook, data=data) as resp:
                    if resp.status in (200, 201, 204):
                        logger.info(f"Backup {filename} synced to Google Drive webhook.")
                        return {"success": True, "method": "webhook", "status": resp.status}
                    else:
                        text = await resp.text()
                        logger.warning(f"Google Drive webhook returned status {resp.status}: {text[:200]}")
        except Exception as e:
            logger.warning(f"Error sending backup to Google Drive webhook: {e}")

    # 3. Native Service Account API upload if configured
    if gdrive_sa_file and os.path.exists(gdrive_sa_file) and gdrive_folder:
        try:
            # We import google oauth2 if installed
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload

            creds = service_account.Credentials.from_service_account_file(
                gdrive_sa_file, scopes=["https://www.googleapis.com/auth/drive.file"]
            )
            service = build("drive", "v3", credentials=creds, cache_discovery=False)
            file_metadata = {
                "name": filename,
                "parents": [gdrive_folder]
            }
            media = MediaFileUpload(file_path, mimetype="application/x-sqlite3", resumable=True)
            uploaded_file = await asyncio.to_thread(
                service.files().create(body=file_metadata, media_body=media, fields="id, name, webViewLink").execute
            )
            logger.info(f"Google Drive API upload completed: file ID {uploaded_file.get('id')}")
            return {
                "success": True,
                "method": "google_api",
                "file_id": uploaded_file.get("id"),
                "link": uploaded_file.get("webViewLink")
            }
        except ImportError:
            logger.debug("Google API client packages not installed; skipping native GDrive client.")
        except Exception as e:
            logger.error(f"Google Drive native API upload error: {e}")

    return {
        "success": False,
        "method": "local_storage",
        "notice": "Backup guardado localmente con integridad OK. Para sincronizar automáticamente con tu Google Drive, configura GDRIVE_BACKUP_WEBHOOK_URL o RCLONE_GDRIVE_REMOTE en .env."
    }


async def create_backup_snapshot(src_db_path: str, reason: str = "auto") -> Dict[str, Any]:
    """
    Perform a safe SQLite online backup of the live database, verify it,
    prune old snapshots, and attempt upload to Google Drive / Cloud.
    """
    if not os.path.exists(src_db_path):
        return {"success": False, "error": f"Base de datos {src_db_path} no encontrada."}

    backup_dir = get_backup_dir()
    stamp = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    dest_file = os.path.join(backup_dir, f"dabot_{stamp}.db")
    filename = os.path.basename(dest_file)

    # 1. SQLite Online Backup API (zero locks, zero corruption during writes)
    def _do_backup():
        sconn = sqlite3.connect(src_db_path, timeout=30)
        dconn = sqlite3.connect(dest_file, timeout=30)
        with dconn:
            sconn.backup(dconn)
        dconn.close()
        sconn.close()
        os.chmod(dest_file, 0o600)

    try:
        await asyncio.to_thread(_do_backup)
    except Exception as e:
        logger.error(f"Failed SQLite online backup to {dest_file}: {e}")
        return {"success": False, "error": str(e)}

    # Remove temporary WAL/SHM copy if created
    for ext in ("-wal", "-shm"):
        wal_f = dest_file + ext
        if os.path.exists(wal_f):
            try:
                os.remove(wal_f)
            except Exception:
                pass

    # 2. Verify integrity
    integrity_ok = await asyncio.to_thread(verify_sqlite_integrity, dest_file)
    if not integrity_ok:
        logger.error(f"Backup file {dest_file} failed integrity verification!")
        return {"success": False, "error": "Integrity check failed"}

    # Compute MD5 & stats
    def _get_md5():
        h = hashlib.md5()
        with open(dest_file, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    md5_hash = await asyncio.to_thread(_get_md5)
    stats = await asyncio.to_thread(get_db_stats, dest_file)

    # 3. Retention: keep last 10 snapshots, remove older
    def _prune_old():
        existing = [
            os.path.join(backup_dir, f) for f in os.listdir(backup_dir)
            if f.startswith("dabot_") and f.endswith(".db")
        ]
        existing.sort()
        for old in existing[:-10]:
            try:
                os.remove(old)
            except Exception:
                pass

    await asyncio.to_thread(_prune_old)

    # 4. Upload to Google Drive / Cloud
    cloud_result = await upload_to_google_drive(dest_file, filename)

    return {
        "success": True,
        "filename": filename,
        "path": dest_file,
        "size_mb": stats["size_mb"],
        "integrity": "ok",
        "md5": md5_hash,
        "stats": stats,
        "cloud": cloud_result,
        "timestamp": datetime.datetime.utcnow().isoformat()
    }


def list_local_backups() -> List[Dict[str, Any]]:
    """List all available backup snapshots in backup directory."""
    backup_dir = get_backup_dir()
    if not os.path.exists(backup_dir):
        return []
    files = [
        f for f in os.listdir(backup_dir)
        if f.startswith("dabot_") and f.endswith(".db")
    ]
    files.sort(reverse=True)
    res = []
    for f in files[:10]:
        fp = os.path.join(backup_dir, f)
        try:
            sz = round(os.path.getsize(fp) / (1024 * 1024), 2)
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(fp)).isoformat()
            res.append({"filename": f, "path": fp, "size_mb": sz, "modified": mtime})
        except Exception:
            pass
    return res
