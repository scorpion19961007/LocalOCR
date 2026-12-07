"""Local result history. No images, input paths, credentials or logs are stored."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS result_history (
    id TEXT PRIMARY KEY,
    created TEXT NOT NULL,
    engine TEXT NOT NULL,
    device TEXT NOT NULL,
    pages INTEGER NOT NULL CHECK(pages > 0),
    source TEXT NOT NULL,
    translation TEXT NOT NULL DEFAULT '',
    structure TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS result_history_created ON result_history(created DESC);
"""


class History:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=0.25)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA secure_delete = ON")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.executescript("BEGIN;\n" + SCHEMA + "PRAGMA user_version = 1;\nCOMMIT;")
            elif version != 1:
                raise sqlite3.DatabaseError("不支持此历史数据库版本。")
            with conn:
                yield conn
        finally:
            conn.close()

    def add(self, result, source):
        data = json.dumps({"tables": result.get("tables", []), "rich": result.get("rich", []),
                           "lines": result.get("lines", [])}, ensure_ascii=False)
        if len(data) + len(source) > 8_000_000:
            raise ValueError("结果过大，未保存到历史；可手动导出。")
        with self.db() as conn:
            conn.execute(
                "INSERT INTO result_history(id,created,engine,device,pages,source,structure) VALUES(?,?,?,?,?,?,?)",
                (result["id"], datetime.now(timezone.utc).isoformat(), result["engine"], result["device"],
                 result["pages"], source, data))

    def translate(self, key, source, translation):
        with self.db() as conn:
            return bool(conn.execute("UPDATE result_history SET translation = ? WHERE id = ? AND source = ?",
                                     (translation, key, source)).rowcount)

    def list(self, query=""):
        with self.db() as conn:
            return conn.execute(
                """SELECT id,created,engine,device,substr(source,1,100) AS snippet
                   FROM result_history WHERE instr(lower(source), lower(?)) > 0
                   OR instr(lower(translation), lower(?)) > 0 OR ? = ''
                   ORDER BY created DESC LIMIT 200""", (query, query, query)).fetchall()

    def load(self, key):
        with self.db() as conn:
            row = conn.execute("SELECT * FROM result_history WHERE id = ?", (key,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result.update(json.loads(result.pop("structure")))
            return result

    def delete(self, key):
        with self.db() as conn:
            conn.execute("DELETE FROM result_history WHERE id = ?", (key,))

    def clear(self):
        with self.db() as conn:
            conn.execute("DELETE FROM result_history")
