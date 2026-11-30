"""体の記録：data/body.db（docs/design/body.md 3.4）。

PIECE・ATTEMPT・KEYEVENT は作るだけで消さない。POLICY は作って、採用の印だけを付ける。
曲の材料は、演奏中に engine が data/body/pieces/<日付>.jsonl に足したもの（聴かれたセクション）を取り込む。
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS piece (
  id INTEGER PRIMARY KEY, src TEXT UNIQUE, day TEXT, created_at REAL, bpm REAL, n_notes INTEGER, notes_json TEXT);
CREATE TABLE IF NOT EXISTS body (name TEXT PRIMARY KEY, spec_json TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS policy (
  version TEXT, body TEXT, parent TEXT, path TEXT, accepted INTEGER, test_f1 REAL, created_at REAL,
  PRIMARY KEY (body, version));
CREATE TABLE IF NOT EXISTS attempt (
  id INTEGER PRIMARY KEY, piece_id INTEGER, test_seed INTEGER, body TEXT, policy TEXT, mode TEXT,
  f1 REAL, precision REAL, recall REAL, timing_ms REAL, vel_err REAL, started_at REAL);
CREATE TABLE IF NOT EXISTS keyevent (attempt_id INTEGER, key INTEGER, t_on REAL, t_off REAL, velocity INTEGER);
CREATE TABLE IF NOT EXISTS session (
  id INTEGER PRIMARY KEY, kind TEXT, policy_from TEXT, policy_to TEXT, accepted INTEGER, minutes REAL,
  n_new INTEGER, n_miss INTEGER, started_at REAL, report_json TEXT);
"""


class Store:
    def __init__(self, data: Path):
        self.data = Path(data)
        self.db = sqlite3.connect(self.data / "body.db")
        self._migrate()
        self.db.executescript(SCHEMA)

    def _migrate(self) -> None:
        """policy の主キーを (body, version) に（体の版ごとに v0 から数え直すため）。行は消さずに写す。"""
        r = self.db.execute("SELECT sql FROM sqlite_master WHERE name = 'policy'").fetchone()
        if r and "PRIMARY KEY (body, version)" not in r[0]:
            self.db.executescript("ALTER TABLE policy RENAME TO policy_old;" + SCHEMA +
                                  "INSERT INTO policy SELECT version, body, parent, path, accepted, test_f1, created_at "
                                  "FROM policy_old; DROP TABLE policy_old;")

    # ---------------------------------------------------------------- 曲
    def import_pieces(self) -> int:
        """data/body/pieces/*.jsonl から、まだ取り込んでいない曲を取り込む。同じ曲番号の続きのセクションを 1 曲にまとめる。"""
        n = 0
        for f in sorted((self.data / "body" / "pieces").glob("*.jsonl")):
            cur, rows = None, []
            groups = []
            for line in f.read_text().splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if cur is None or r["piece"] != cur:
                    if rows:
                        groups.append(rows)
                    cur, rows = r["piece"], []
                rows.append(r)
            if rows:
                groups.append(rows)
            for g in groups:
                notes, off = [], 0.0
                for r in g:
                    notes += [[off + x[0]] + x[1:] for x in r["notes"]]
                    off += r["duration"]
                if not notes:
                    continue
                src = f"{f.stem}:{g[0]['at']}"
                c = self.db.execute("INSERT OR IGNORE INTO piece (src, day, created_at, bpm, n_notes, notes_json) "
                                    "VALUES (?,?,?,?,?,?)", (src, f.stem, g[0]["at"], g[0]["bpm"], len(notes),
                                                             json.dumps(notes)))
                n += c.rowcount
        self.db.commit()
        return n

    def pieces(self, day: str | None = None, before: str | None = None) -> list[tuple[int, list]]:
        q, args = "SELECT id, notes_json FROM piece", []
        if day:
            q, args = q + " WHERE day = ?", [day]
        elif before:
            q, args = q + " WHERE day < ?", [before]
        return [(i, [tuple(x) for x in json.loads(js)]) for i, js in self.db.execute(q + " ORDER BY id", args)]

    # ---------------------------------------------------------------- 方策
    def ensure_body(self, spec, name: str | None = None) -> None:
        from dataclasses import asdict
        self.db.execute("INSERT OR IGNORE INTO body VALUES (?,?,?)",
                        (name or spec.name, json.dumps(asdict(spec)), time.time()))
        self.db.commit()

    def current(self, body: str) -> dict | None:
        r = self.db.execute("SELECT version, path, test_f1 FROM policy WHERE body = ? AND accepted = 1 "
                            "ORDER BY created_at DESC LIMIT 1", (body,)).fetchone()
        return {"version": r[0], "path": r[1], "test_f1": r[2]} if r else None

    def versions(self, body: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT version FROM policy WHERE body = ?", (body,))]

    def add_policy(self, version, body, parent, path, accepted, test_f1) -> None:
        self.db.execute("INSERT OR REPLACE INTO policy (version, body, parent, path, accepted, test_f1, created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (version, body, parent, path, int(accepted), test_f1, time.time()))
        self.db.commit()

    # ---------------------------------------------------------------- 演奏と練習
    def add_attempt(self, piece_id, test_seed, body, policy, score: dict, events) -> int:
        c = self.db.execute("INSERT INTO attempt (piece_id, test_seed, body, policy, mode, f1, precision, recall, "
                            "timing_ms, vel_err, started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (piece_id, test_seed, body, policy, "sim", score["f1"], score["precision"],
                             score["recall"], score["timing_ms"], score["vel_err"], time.time()))
        aid = c.lastrowid
        self.db.executemany("INSERT INTO keyevent VALUES (?,?,?,?,?)",
                            [(aid, e[0], e[1], e[2], e[3]) for e in events])
        self.db.commit()
        return aid

    def add_session(self, kind, p_from, p_to, accepted, minutes, n_new, n_miss, report: dict) -> None:
        self.db.execute("INSERT INTO session (kind, policy_from, policy_to, accepted, minutes, n_new, n_miss, "
                        "started_at, report_json) VALUES (?,?,?,?,?,?,?,?,?)",
                        (kind, p_from, p_to, int(accepted), minutes, n_new, n_miss, time.time(), json.dumps(report)))
        self.db.commit()
