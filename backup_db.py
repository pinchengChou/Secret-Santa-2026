"""Online SQLite snapshots; keep private, since snapshots include participant information."""
import sqlite3, os, secrets
from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing

def snapshot(db, folder, keep=336):
    db=Path(db); folder=Path(folder); folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not db.is_file(): raise FileNotFoundError(db)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    dest=folder/f'gift-{stamp}-{secrets.token_hex(3)}.sqlite3'
    temp=dest.with_suffix('.tmp')
    try:
        fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.close(fd)
        with closing(sqlite3.connect(str(db),timeout=20)) as src, closing(sqlite3.connect(str(temp),timeout=20)) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise RuntimeError('Backup integrity check failed')
        # Explicit close required for Windows rename.
        os.replace(temp,dest)
    finally:
        if temp.exists(): temp.unlink()
    for old in sorted(folder.glob('gift-*.sqlite3'),reverse=True)[keep:]: old.unlink(missing_ok=True)
    return dest
