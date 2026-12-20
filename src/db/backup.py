"""Safety copies of the database.

Everything the application knows (patients, curves, report texts) lives in one
SQLite file. A copy is made once a day, when the application starts, into a
"Backups" folder beside it; the most recent ones are kept.
"""
import os
import re
import sqlite3
from datetime import date
from typing import List, Optional

BACKUP_FOLDER = "Backups"
KEEP = 14
_NAME = re.compile(r"^dppg_manager_(\d{4}-\d{2}-\d{2})\.db$")


def backup_folder(db_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), BACKUP_FOLDER)


def copy_database(db_path: str, destination: str) -> str:
    """Copy the database to `destination` and check that the copy is sound.

    Uses SQLite's own backup, which gives a consistent copy even while the
    application has the file open. The copy is written under a temporary name
    and renamed at the end, so an interrupted copy never looks like a good one.
    """
    if not os.path.isfile(db_path):
        raise FileNotFoundError(db_path)
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    partial = destination + ".partial"
    if os.path.exists(partial):
        os.remove(partial)
    try:
        source = sqlite3.connect(f"file:{_uri(db_path)}?mode=ro", uri=True)
        try:
            target = sqlite3.connect(partial)
            try:
                source.backup(target)
                verdict = target.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                target.close()
        finally:
            source.close()
        if verdict != "ok":
            raise RuntimeError(f"a cópia não passou na verificação: {verdict}")
        os.replace(partial, destination)
    finally:
        # An interrupted copy holds patient data: it does not stay behind.
        if os.path.exists(partial):
            os.remove(partial)
    return destination


def list_backups(db_path: str) -> List[str]:
    """Automatic copies, oldest first."""
    folder = backup_folder(db_path)
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if _NAME.match(n)]


def daily_backup(db_path: str, today: Optional[date] = None, keep: int = KEEP) -> Optional[str]:
    """Make today's copy if there is none yet. Returns its path, or None.

    A database without patients is not worth a copy, and would in time push
    out the copies that matter.
    """
    if not os.path.isfile(db_path) or _patient_count(db_path) == 0:
        return None
    today = today or date.today()
    destination = os.path.join(backup_folder(db_path), f"dppg_manager_{today.isoformat()}.db")
    if os.path.exists(destination):
        return None
    copy_database(db_path, destination)
    for old in list_backups(db_path)[:-keep]:
        os.remove(old)
    return destination


def _patient_count(db_path: str) -> int:
    try:
        connection = sqlite3.connect(f"file:{_uri(db_path)}?mode=ro", uri=True)
        try:
            return connection.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error:
        return 0


def _uri(path: str) -> str:
    from urllib.parse import quote
    return quote(os.path.abspath(path).replace(os.sep, "/"))
