import json
import sqlite3
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, body TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                  run_id TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL);
            ''')

    def connect(self):
        return sqlite3.connect(str(self.path), timeout=30)

    def save(self, run):
        run["updated_at"] = now()
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?)", (run["id"], json.dumps(run, ensure_ascii=False)))

    def get(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT body FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise ValueError("运行不存在")
        return json.loads(row[0])

    def project_run(self, run_id, project):
        run = self.get(run_id)
        if not project or run["project"] != project:
            raise ValueError("运行不属于当前项目，请先切换项目")
        return run

    def list(self, project=None):
        with self.connect() as db:
            if project is None:
                rows = db.execute("SELECT body FROM runs ORDER BY rowid DESC LIMIT 100")
            else:
                rows = db.execute("SELECT body FROM runs WHERE json_extract(body, '$.project') = ? "
                                  "ORDER BY rowid DESC LIMIT 100", (project,))
            return [json.loads(r[0]) for r in rows]

    def event(self, run_id, kind, body):
        with self.connect() as db:
            db.execute("INSERT INTO events(run_id,time,kind,body) VALUES (?,?,?,?)", (run_id, now(), kind, json.dumps(body, ensure_ascii=False)))

    def events(self, run_id, after=0):
        with self.connect() as db:
            return [{"seq": r[0], "time": r[1], "kind": r[2], "data": json.loads(r[3])}
                    for r in db.execute("SELECT seq,time,kind,body FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 500", (run_id, after))]
