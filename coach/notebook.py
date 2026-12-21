"""Only explicit bookmarks and explicit category preferences are persisted."""
from datetime import datetime
from pathlib import Path
import sqlite3


SCOPES = ("报告", "阅读", "编程", "其他")


def clean(value, limit=96):
    if not isinstance(value, str):
        raise ValueError("请填写文字")
    value = " ".join(value.split()).strip()
    if not value or len(value) > limit or not value.isprintable():
        raise ValueError(f"请输入 1～{limit} 个可显示字符")
    return value


class Notebook:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._db = None

    @property
    def db(self):
        if self._db is None:
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path or ":memory:", timeout=1.5)
            try:
                conn.executescript("""
                    PRAGMA secure_delete=ON;
                    CREATE TABLE IF NOT EXISTS notes (
                        scope TEXT NOT NULL, task TEXT NOT NULL, next_step TEXT NOT NULL,
                        saved TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(scope, task));
                    CREATE TABLE IF NOT EXISTS preferences (
                        scope TEXT PRIMARY KEY, confirmed_at TEXT NOT NULL, source TEXT NOT NULL);
                """)
            except sqlite3.Error:
                conn.close()
                raise
            self._db = conn
        return self._db

    @property
    def exists(self):
        return self._db is not None or bool(self.path and self.path.exists())

    def save(self, scope, task, step):
        assert scope in SCOPES
        with self.db as conn:
            conn.execute("INSERT OR REPLACE INTO notes VALUES (?,?,?,?,0)",
                         (scope, clean(task), clean(step, 140), datetime.now().isoformat(timespec="seconds")))

    # Existing notes use shown=0 (pending) or 1 (shown). A completed task
    # keeps its editable note but cannot be resumed, even after a restart.
    def finish(self, scope, task):
        if self.exists:
            with self.db as conn:
                conn.execute("UPDATE notes SET shown=2 WHERE scope=? AND task=?", (scope, clean(task)))

    def completed(self, scope, task):
        return self.exists and self.db.execute(
            "SELECT 1 FROM notes WHERE scope=? AND task=? AND shown=2", (scope, clean(task))).fetchone() is not None

    def edit(self, scope, task, step):
        if self.exists:
            with self.db as conn:
                edited = conn.execute("""UPDATE notes SET next_step=?, saved=?,
                    shown=CASE WHEN shown=2 THEN 2 ELSE 0 END WHERE scope=? AND task=?""",
                    (clean(step, 140), datetime.now().isoformat(timespec="seconds"), scope, clean(task)))
                if edited.rowcount:
                    return
        raise ValueError("这项进度已不存在。")

    def take_once(self, scope, task):
        if not self.exists:
            return None
        with self.db as conn:
            # One atomic consumption even if two windows reopen the same task.
            row = conn.execute("""UPDATE notes SET shown=1
                WHERE scope=? AND task=? AND shown=0 RETURNING next_step""",
                               (scope, clean(task))).fetchone()
        return row[0] if row else None

    def get(self, scope, task):
        if not self.exists:
            return None
        row = self.db.execute("SELECT next_step FROM notes WHERE scope=? AND task=?",
                              (scope, clean(task))).fetchone()
        return row[0] if row else None

    def notes(self):
        if not self.exists:
            return []
        return self.db.execute("SELECT scope,task,next_step,shown FROM notes ORDER BY saved DESC,rowid DESC").fetchall()

    def remove(self, scope, task):
        if self.exists:
            with self.db as conn:
                conn.execute("DELETE FROM notes WHERE scope=? AND task=?", (scope, clean(task)))

    def prefers_save(self, scope):
        return self.exists and self.db.execute(
            "SELECT 1 FROM preferences WHERE scope=?", (scope,)).fetchone() is not None

    def set_preference(self, scope, yes):
        if scope not in SCOPES or type(yes) is not bool:
            raise ValueError("无效偏好")
        if not yes and not self.exists:
            return
        with self.db as conn:
            if yes:
                conn.execute("INSERT OR REPLACE INTO preferences VALUES (?,?,?)",
                             (scope, datetime.now().isoformat(timespec='seconds'), "user_confirmed"))
            else:
                conn.execute("DELETE FROM preferences WHERE scope=?", (scope,))

    def clear(self):
        if self.exists:
            with self.db as conn:
                conn.execute("DELETE FROM notes")
                conn.execute("DELETE FROM preferences")

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None
