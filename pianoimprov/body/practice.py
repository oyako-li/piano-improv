"""夜の練習：学び続けるループの 1 回（docs/design/body.md 2.3・3.2）。

  .venv/bin/python -m pianoimprov.body.practice                 # 今日の曲で練習（既定 300 回の更新、CPU で約 10 分）
  .venv/bin/python -m pianoimprov.body.practice --day 20261127 --iters 100

1. engine が貯めた曲（data/body/pieces/*.jsonl、聴かれたセクション）を data/body.db に取り込む
2. いまの版で、その日の曲を弾いてみる（記録を残し、外した音を集める）
3. 新しい曲・外した部分・古い曲を混ぜて、いまの版から続けて練習する（混ぜる割合は --mix）
4. 検査の 8 曲（seed 1..8、練習には使わない）で、新しい版の F1 が前の版を下回らず、時刻と強さのずれも悪くならないときだけ採用する
5. data/body.db の session と data/body/report.jsonl に結果を残す
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

from . import play, scene
from .store import Store
from .train import SEG, TEST_SEEDS, Trainer, random_window, test_piece, window

DATA = Path(os.environ.get("PIANO_DATA", Path(__file__).resolve().parents[2] / "data"))
MAX_DAY_PIECES = 12          # 1 日の曲のうち、弾いてみる数の上限（長い日は新しい順に）
MARGIN = {"timing_abs_ms": 1.0, "vel_err": 1.0}    # 採用で許す悪化（検査の 8 曲の平均で）


def _mean(rows, k):
    xs = [r[k] for r in rows if r.get(k) is not None]
    return round(float(np.mean(xs)), 4) if xs else None


def test(tr: Trainer, store: Store, w, version: str, body: str) -> dict:
    """検査の 8 曲を弾く。記録を残して、平均と曲ごとの F1 を返す。"""
    res = tr.perform(w, [test_piece(s) for s in TEST_SEEDS])
    rows = []
    for s, (sc, ev, _) in zip(TEST_SEEDS, res):
        store.add_attempt(None, s, body, version, sc, ev)
        rows.append(sc)
    return {"f1": _mean(rows, "f1"), "precision": _mean(rows, "precision"), "recall": _mean(rows, "recall"),
            "timing_abs_ms": _mean(rows, "timing_abs_ms"), "vel_err": _mean(rows, "vel_err"),
            "per_piece": [round(r["f1"], 3) for r in rows]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=time.strftime("%Y%m%d"))
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--eps-per-iter", type=int, default=28)
    ap.add_argument("--mix", default="0.4,0.3,0.3", help="新しい曲,外した部分,古い曲 の割合")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    t_start = time.time()
    spec = scene.SIMPLE_HANDS
    body = f"{spec.name}+{play.SCRIPT}"       # 体と台本の弾き手の組。どちらかが変わったら v0 から
    store = Store(DATA)
    store.ensure_body(spec, body)
    pol_dir = DATA / "body" / "policies" / body
    report = DATA / "body" / "report.jsonl"
    n_imported = store.import_pieces()
    cur = store.current(body)
    seed = a.seed if a.seed is not None else int(time.time()) % 10 ** 6
    tr = Trainer(cur["path"] if cur else None, a.workers, seed)
    rng = np.random.default_rng(seed)

    # 前の版がまだ無ければ、補正ゼロ（台本どおり）を v0 として登録する
    if cur is None:
        path = pol_dir / "v0.pt"
        tr.save(path)
        store.add_policy("v0", body, None, str(path), True, None)
        cur = store.current(body)
    # いまの版を検査し直して、比べる相手にする（コードの変更で前の値が古くなっていることがあるので）
    t_cur = test(tr, store, tr.weights(), cur["version"], body)
    print(json.dumps({"current": cur["version"], "test": t_cur}, ensure_ascii=False), flush=True)

    # その日の曲をいまの版で弾いてみる。外した音のまわりを「外した部分」にする
    day = store.pieces(day=a.day)[-MAX_DAY_PIECES:]
    old = store.pieces(before=a.day)
    w_cur = tr.weights()
    misses: list[list] = []
    day_rows = []
    if day:
        for (pid, ns), (sc, ev, dropped) in zip(day, tr.perform(w_cur, [list(ns) for _, ns in day])):
            store.add_attempt(pid, None, body, cur["version"], sc, ev)
            day_rows.append(sc)
            for t, _ in sc["missed"]:
                misses.append((pid, t))
    by_id = {pid: ns for pid, ns in day}

    def draw() -> list | int:
        u = rng.random()
        mx = [float(x) for x in a.mix.split(",")]
        if day and u < mx[0]:
            return random_window(list(day[rng.integers(len(day))][1]), rng)
        if misses and u < mx[0] + mx[1]:
            pid, t = misses[rng.integers(len(misses))]
            return window(list(by_id[pid]), max(0.0, t - rng.uniform(1.0, SEG - 2.0)))
        if old and rng.random() < 0.5:
            return random_window(list(old[rng.integers(len(old))][1]), rng)
        return int(rng.integers(100, 10 ** 6))       # 古い曲が足りない分は、初期設定の好みの作曲で

    vs = store.versions(body)
    nxt = f"v{1 + max(int(v[1:]) for v in vs if v[1:].isdigit())}"
    out = pol_dir / f"{nxt}.pt"
    log = out.with_suffix(".jsonl").open("a")
    for _ in range(a.iters):
        row = tr.iterate([draw() for _ in range(a.eps_per_iter)])
        log.write(json.dumps(row) + "\n"); log.flush()
    tr.save(out)

    # 採用するか：検査の 8 曲で、前の版を下回らないこと（前の版の値は登録したときの検査）
    t_new = test(tr, store, tr.weights(), nxt, body)
    # 当たりが減らず、時刻のずれ・強さのずれも（ゆらぎの分 MARGIN を超えて）悪くならないこと
    accepted = (t_new["f1"] >= t_cur["f1"] and t_new["timing_abs_ms"] <= t_cur["timing_abs_ms"] + MARGIN["timing_abs_ms"]
                and t_new["vel_err"] <= t_cur["vel_err"] + MARGIN["vel_err"])
    store.add_policy(nxt, body, cur["version"], str(out), accepted, t_new["f1"])
    minutes = round((time.time() - t_start) / 60, 1)
    rep = {"at": time.strftime("%Y-%m-%d %H:%M"), "day": a.day, "body": body, "from": cur["version"], "to": nxt,
           "accepted": accepted, "test_before": t_cur["f1"], "test_before_detail": t_cur, "test": t_new, "iters": a.iters,
           "imported": n_imported, "day_pieces": len(day), "old_pieces": len(old), "misses": len(misses),
           "day_f1_before": _mean(day_rows, "f1"), "minutes": minutes}
    store.add_session("night", cur["version"], nxt, accepted, minutes, len(day), len(misses), rep)
    with report.open("a") as f:
        f.write(json.dumps(rep, ensure_ascii=False) + "\n")
    print(json.dumps(rep, ensure_ascii=False), flush=True)
    tr.close()


if __name__ == "__main__":
    main()
