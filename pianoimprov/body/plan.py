"""運指と手の位置の計画：音符列 → 「どの手の、どの指が、どの鍵を、いつからいつまで」。

手ごとに、同時に鳴り始める音（30ms 以内）を 1 つの和音にまとめ、和音ごとに「指の割り当て」と「手の位置」を
動的計画法で選ぶ。コストは手の移動・親指と小指の黒鍵・指の開きすぎ・押さえている指の使い回し。
届かない和音は、外側の音から弾かない印を付ける（作曲への制限 `capability` の材料になる）。

段 0 は手を楽譜の声部で決める（lh → 左手、mel / rh → 右手）。声部の無い音（耳コピの曲。part が "auto"）は、
`split_hands` で、同時に鳴る音ごとに「どこで左右に分けるか」を、弾けなくなる音が少なく、手の移動が少ないように選ぶ。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

from . import keyboard as K
from .scene import BodySpec

CHORD_WIN = 0.08        # 手の位置を 1 つに決める範囲（ずらして弾く和音も 1 つに）
CENTER = 0.3            # 手の位置を、届く区間の真ん中へ寄せる割合（寄せると手が和音ごとに少しずつ動く）
SETTLE = 0.10           # 手が着いてから押し始めるまでに見込む時間


@dataclass
class Target:
    hand: str
    finger: int
    pitch: int
    t_on: float
    t_off: float
    vel: int
    chord: int          # 手ごとの和音の番号


@dataclass
class Chord:
    hand: str
    t: float
    hx: float           # この和音を弾くときの手の位置
    move_start: float   # 前の和音の位置からここへ動き始める時刻
    targets: list[Target] = field(default_factory=list)


@dataclass
class Plan:
    targets: list[Target]
    chords: dict[str, list[Chord]]
    dropped: list[tuple[str, float, int, str]]   # (手, 時刻, 音高, 理由)
    notes: list                                   # 計画の元の音符（弾くべき音すべて）


def _assignments(n: int, hand: str):
    """x の小さい順の n 音に、指の番号を順序を保って割り当てる候補。右手は親指が左、左手は親指が右。"""
    for combo in combinations(range(5), n):
        yield combo if hand == "rh" else tuple(reversed(combo))


def _interval(spec: BodySpec, hand: str, xs: list[float], fingers: tuple[int, ...]) -> tuple[float, float] | None:
    lo, hi = -1e9, 1e9
    for x, k in zip(xs, fingers):
        c = x - spec.finger_offset(hand, k)
        lo, hi = max(lo, c - spec.abd[k]), min(hi, c + spec.abd[k])
    return (lo, hi) if lo <= hi else None


def _fit(spec: BodySpec, hand: str, xs: list[float]) -> tuple[int, float | None]:
    """x の小さい順の音を片手で弾くとき、届かずに落とす音の数と、手の位置の目安（区間の真ん中）。"""
    xs = list(xs)
    drop = 0
    while xs:
        if len(xs) <= 5:
            ivs = [iv for fs in _assignments(len(xs), hand) if (iv := _interval(spec, hand, xs, fs))]
            if ivs:
                lo, hi = max(ivs, key=lambda iv: iv[1] - iv[0])
                return drop, (lo + hi) / 2
        xs = xs[1:] if hand == "rh" else xs[:-1]          # _solve と同じく、外側から落とす
        drop += 1
    return drop, None


SPLIT_DROP = 10.0       # 落とす音 1 つのコスト（手の移動 1 指分を 0.3 として）
SPLIT_GAP = 4           # 両手の真ん中の間を、少なくとも指の付け根この数の間隔あける（重ならないように）


def split_hands(notes: list, spec: BodySpec) -> list:
    """声部の無い音を左右の手に分ける。同時に鳴り始める音（CHORD_WIN 以内）ごとに、低い方から何音を左手にするかを
    動的計画法で選ぶ：コストは落とす音・手の移動・両手の近すぎ。返すのは part を "lh" / "rh" にした音符。"""
    ns = sorted((n for n in notes if K.LOW <= n[2] <= K.HIGH), key=lambda n: n[0])
    groups: list[list] = []
    for n in ns:
        if groups and n[0] - groups[-1][0][0] <= CHORD_WIN and n[2] not in {g[2] for g in groups[-1]}:
            groups[-1].append(n)
        else:
            groups.append([n])
    groups = [sorted(g, key=lambda n: K.KEYS[n[2]].x) for g in groups]
    # 各和音の、分け方 s（低い方から s 音を左手）ごとの (固有のコスト, 左手の位置, 右手の位置)
    opts = []
    for g in groups:
        xs = [K.KEYS[n[2]].x for n in g]
        row = []
        for s in range(len(g) + 1):
            dl, cl = _fit(spec, "lh", xs[:s])
            dr, cr = _fit(spec, "rh", xs[s:])
            c = SPLIT_DROP * (dl + dr)
            if cl is not None and cr is not None and cr - cl < SPLIT_GAP * spec.spacing:
                c += SPLIT_DROP * 0.5
            row.append((c, cl, cr))
        opts.append(row)
    # 動的計画法。状態は分け方。手の位置は、その手が弾かない和音では前の位置のまま
    best = []      # 和音ごと：分け方 → (累積コスト, 左手, 右手, 前の分け方)
    for i, row in enumerate(opts):
        cur = []
        for c, cl, cr in row:
            if i == 0:
                cur.append((c, cl, cr, -1))
                continue
            b = None
            for j, (pc, pl, pr, _) in enumerate(best[-1]):
                cost = pc + c
                for a, b_ in ((cl, pl), (cr, pr)):
                    if a is not None and b_ is not None:
                        cost += 0.3 * abs(a - b_) / spec.spacing
                l2 = cl if cl is not None else pl
                r2 = cr if cr is not None else pr
                if l2 is not None and r2 is not None and r2 - l2 < SPLIT_GAP * spec.spacing:
                    cost += SPLIT_DROP * 0.5
                if b is None or cost < b[0]:
                    b = (cost, l2, r2, j)
            cur.append(b)
        best.append(cur)
    out = []
    j = min(range(len(best[-1])), key=lambda k: best[-1][k][0]) if best else None
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        out += [tuple(n[:4]) + ("lh" if k < j else "rh",) + tuple(n[5:]) for k, n in enumerate(g)]
        j = best[i][j][3]
    return sorted(out, key=lambda n: n[0])


def plan(notes: list, spec: BodySpec) -> Plan:
    """notes: (t, dur, pitch, vel, part) の並び（秒）。part が "auto" の音は split_hands で左右に分ける。"""
    auto = [n for n in notes if n[4] == "auto"]
    if auto:
        notes = [n for n in notes if n[4] != "auto"] + split_hands(auto, spec)
    by_hand: dict[str, list] = {"lh": [], "rh": []}
    dropped = []
    for n in notes:
        t, dur, pitch, vel, part = n[:5]
        if not (K.LOW <= pitch <= K.HIGH):
            dropped.append(("-", t, pitch, "range"))
            continue
        by_hand["lh" if part == "lh" else "rh"].append((t, dur, pitch, vel))
    targets: list[Target] = []
    chords: dict[str, list[Chord]] = {}
    for hand, ns in by_hand.items():
        ns.sort()
        groups: list[list] = []
        for n in ns:
            if groups and n[0] - groups[-1][0][0] <= CHORD_WIN and n[2] not in {g[2] for g in groups[-1]}:
                groups[-1].append(n)
            else:
                groups.append([n])
        chords[hand] = _solve(hand, groups, spec, targets, dropped)
    targets.sort(key=lambda g: g.t_on)
    return Plan(targets, chords, dropped, notes)


def _solve(hand, groups, spec: BodySpec, targets, dropped) -> list[Chord]:
    # 各和音の候補：(指の組, 区間, 固有のコスト, 使う音)
    cands = []
    for g in groups:
        g = sorted(g, key=lambda n: K.KEYS[n[2]].x)
        keep = list(g)
        opts = []
        while keep:
            xs = [K.KEYS[n[2]].x for n in keep]
            if len(keep) <= 5:
                for fs in _assignments(len(keep), hand):
                    iv = _interval(spec, hand, xs, fs)
                    if iv is None:
                        continue
                    c = 0.0
                    for n, k in zip(keep, fs):
                        if K.is_black(n[2]) and k in (0, 4):
                            c += 0.6 if k == 0 else 0.3
                    opts.append((fs, iv, c, keep))
            if opts:
                break
            # 届かない：真ん中から遠い外側の音を弾かないことにする（旋律の右手は一番上、左手は一番下を残す）
            far = keep[0] if hand == "rh" else keep[-1]
            keep = [n for n in keep if n is not far]
            dropped.append((hand, far[0], far[2], "span"))
        cands.append(opts)
    # 動的計画法（手の位置は、前の位置をその候補の区間に寄せた値で近似する）
    INF = float("inf")
    best: list[list[tuple[float, float, int]]] = []   # (累積コスト, hx, 前の候補)
    prev_t = None
    for i, opts in enumerate(cands):
        row = []
        t = groups[i][0][0]
        for fs, (lo, hi), c, keep in opts:
            mid = (lo + hi) / 2
            if i == 0 or not best[i - 1]:
                row.append((c, mid, -1))
                continue
            b = (INF, mid, -1)
            for j, (pc, phx, _) in enumerate(best[i - 1]):
                hx = min(max(phx, lo), hi)
                # 区間の端に寄りすぎないよう、少しだけ真ん中へ
                hx = hx + CENTER * (mid - hx)
                move = abs(hx - phx)
                dt = max(1e-3, t - prev_t)
                cost = pc + c + move / spec.spacing
                if move / dt > spec.v_hand * 0.7:
                    cost += 3.0
                pfs = cands[i - 1][j][0]
                cost += 0.15 * len(set(pfs) & set(fs))        # 同じ指の連続（押さえ直し）
                if cost < b[0]:
                    b = (cost, hx, j)
            row.append(b)
        best.append(row)
        prev_t = t
    # たどり直す
    choice = [None] * len(cands)
    j = None
    for i in range(len(cands) - 1, -1, -1):
        if not best[i]:
            j = None
            continue
        if j is None:
            j = min(range(len(best[i])), key=lambda k: best[i][k][0])
        choice[i] = (j, best[i][j][1])
        j = best[i][j][2] if best[i][j][2] >= 0 else None
    out: list[Chord] = []
    finger_busy: dict[int, Target] = {}
    prev_hx = None
    for i, ch in enumerate(choice):
        if ch is None:
            continue
        j, hx = ch
        fs, iv, c, keep = cands[i][j]
        t = groups[i][0][0]
        move = 0.0 if prev_hx is None else abs(hx - prev_hx)
        move_start = t - (move / spec.v_hand * 1.4 + SETTLE) if move > 1e-4 else t
        chord = Chord(hand, t, hx, move_start)
        ci = len(out)
        # 前に押さえている音：同じ指を使うなら和音の少し前に、手が動いて指が届かなくなるなら動き始めに離す
        # （和音の時刻より前に終わる音でも、手が動き始めたあとまで押さえていれば早める。押さえたまま手が動くと、
        #   指が鍵盤をこすって通り道の鍵を次々に鳴らす。scripted-v3 で直した）
        for k, tg in list(finger_busy.items()):
            reach = abs(K.KEYS[tg.pitch].x - spec.finger_offset(hand, k) - hx) <= spec.abd[k]
            lim = tg.t_off
            if k in fs:
                lim = min(lim, t - 0.04)
            if not reach:
                lim = min(lim, move_start)
            tg.t_off = max(tg.t_on + 0.05, lim)
            if tg.t_off <= t:
                del finger_busy[k]
        for n, k in zip(keep, fs):
            tg = Target(hand, k, n[2], n[0], n[0] + n[1], int(n[3]), ci)
            chord.targets.append(tg)
            targets.append(tg)
            finger_busy[k] = tg
        out.append(chord)
        prev_hx = hx
    for tg in targets:
        tg.t_off = max(tg.t_off, tg.t_on + 0.05)
    return out
