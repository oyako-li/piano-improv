"""サウンドトラック：「弾いて」で渡された曲を覚えておき、即興の曲のあいだに、ときどき自分から弾く。

覚えるのは耳コピのファイル（data/covers/*.json）への参照だけ。一覧は data/soundtrack.json。
次に弾くのは、いちばん長く弾いていない曲。耳コピの音や録音は公開しない（data/ はコミットしない）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

EVERY = 4          # 即興の曲を何曲弾いたら、サウンドトラックから 1 曲弾くか


class Soundtrack:
    def __init__(self, data: Path):
        self.path = Path(data) / "soundtrack.json"
        self.covers = Path(data) / "covers"
        self.items: list[dict] = []
        if self.path.is_file():
            try:
                self.items = json.loads(self.path.read_text())
            except json.JSONDecodeError:
                self.items = []
        if not self.path.is_file():
            self._backfill()

    def _backfill(self) -> None:
        """一覧がまだ無いとき：これまでに「弾いて」で写した曲（data/covers/）を全部入れる。"""
        for f in sorted(self.covers.glob("*.json"), key=lambda p: p.stat().st_mtime):
            try:
                info = json.loads(f.read_text()).get("info", {})
            except (OSError, json.JSONDecodeError):
                continue
            self.items.append({"cover": f.name, "title": info.get("title", f.stem), "src": info.get("src", ""),
                               "added_at": f.stat().st_mtime, "last_played": f.stat().st_mtime, "plays": 1})
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1))
        tmp.replace(self.path)

    def add(self, cover: Path, title: str, src: str) -> bool:
        """曲を覚える（もう入っていれば、弾いた印だけ付ける）。新しく入れたら True。"""
        now = time.time()
        for it in self.items:
            if it["cover"] == cover.name:
                it.update(title=title, last_played=now, plays=it.get("plays", 0) + 1)
                self._save()
                return False
        self.items.append({"cover": cover.name, "title": title, "src": src, "added_at": now,
                           "last_played": now, "plays": 1})
        self._save()
        return True

    def next(self) -> dict | None:
        """次に弾く曲（いちばん長く弾いていないもの。耳コピのファイルが消えた曲は飛ばす）。"""
        ok = [it for it in self.items if (self.covers / it["cover"]).is_file()]
        return min(ok, key=lambda it: it.get("last_played", 0)) if ok else None

    def played(self, item: dict) -> None:
        item["last_played"] = time.time()
        item["plays"] = item.get("plays", 0) + 1
        self._save()

    def get(self, cover: str) -> dict | None:
        return next((it for it in self.items if it["cover"] == cover), None)

    def remove(self, cover: str) -> bool:
        """一覧から外す（耳コピのファイルは消さない。もう一度「弾いて」と言えば、写し直さずに戻る）。"""
        n = len(self.items)
        self.items = [it for it in self.items if it["cover"] != cover]
        if len(self.items) != n:
            self._save()
        return len(self.items) != n

    def list(self) -> list[dict]:
        return [{"id": it["cover"], "title": it["title"], "plays": it.get("plays", 0),
                 "added_at": it.get("added_at"), "last_played": it.get("last_played")} for it in self.items]
