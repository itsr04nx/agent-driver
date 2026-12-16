#!/usr/bin/env bash
# Copy the current desktop Firefox profile into the Playwright profile copy.
# Uses safe file copy + offline WAL checkpoint so it never deadlocks on Firefox's open DB lock.
set -euo pipefail

SRC="/config/.config/mozilla/firefox/2wslknhv.default-release"
DST="/config/agent-driver/profiles/firefox-auth"
TMP="${DST}.sync-tmp"

if [ ! -d "$SRC" ]; then
  echo "source Firefox profile not found: $SRC" >&2
  exit 1
fi
rm -rf "$TMP"
mkdir -p "$TMP"
cd "$SRC"
set +e
tar --exclude=cache2 --exclude=startupCache --exclude=minidumps \
    --exclude=lock --exclude=.parentlock --exclude=parent.lock -cf - . | (cd "$TMP" && tar -xf -)
tar_rc=$?
set -e
if [ "$tar_rc" -ne 0 ]; then
  echo "note: profile files changed during copy (tar rc=$tar_rc); snapshotting DBs cleanly" >&2
fi

python3 - <<'PY'
import os, shutil, sqlite3, glob

src_dir = '/config/.config/mozilla/firefox/2wslknhv.default-release'
tmp_dir = '/config/agent-driver/profiles/firefox-auth.sync-tmp'

for db_name in ('cookies.sqlite', 'webappsstore.sqlite'):
    src = os.path.join(src_dir, db_name)
    dst = os.path.join(tmp_dir, db_name)
    if not os.path.exists(src):
        continue
    for p in glob.glob(dst + '*'):
        try: os.remove(p)
        except FileNotFoundError: pass
    for suffix in ('', '-wal', '-shm'):
        sp = src + suffix
        if os.path.exists(sp):
            shutil.copy2(sp, dst + suffix)
    try:
        conn = sqlite3.connect(dst, timeout=5)
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        cnt = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        conn.close()
        for suffix in ('-wal', '-shm'):
            try: os.remove(dst + suffix)
            except FileNotFoundError: pass
        if db_name == 'cookies.sqlite':
            v = sqlite3.connect(dst)
            cc = v.execute('SELECT count(*) FROM moz_cookies').fetchone()[0]
            v.close()
            print(f'cookies snapshot: {cc} cookies cleanly synced')
    except Exception as e:
        print(f'warning checkpointing {db_name}: {e}')
PY

rm -rf "$DST"
mv "$TMP" "$DST"
chown -R 1000:1000 "$DST" 2>/dev/null || true
chmod -R u+rwX,go-rwx "$DST" 2>/dev/null || true
echo "synced Firefox profile -> $DST"
