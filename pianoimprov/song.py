"""歌の形の曲（Composer form="song"）：アニメのエンディング主題歌のような、ピアノで弾く 1 曲。

組み立てる曲（form="build"）は、ひとつの音形に層を足していく形で、旋律は 2 小節の動機をくり返すだけだった。
場面ごとに和声も変わるので、「歌」に聞こえる区切り（フレーズ）も、覚えられるサビも無かった。
ここでは J-POP の歌の形で、1 曲ぶんの旋律を先に作曲してから弾く：

  イントロ（サビの頭）→ A メロ → A メロ′ → B メロ → サビ → 間奏 → A メロ（2 番）→ B メロ → サビ
  → C メロ → 落ちサビ → ラスサビ（半音上へ転調）→ アウトロ（サビの頭で閉じる）

- 旋律は歌のように作る：2 小節で 1 フレーズ（息つぎで切る）、4 フレーズで 8 小節。
  1・3 番目は同じ動機、2 番目はその答え（終わりだけ変える）、4 番目で終止。サビは高く、長い音で始まる
- 同じメロディは同じ旋律で戻る（2 番の A メロ・B メロ・サビ、落ちサビ、ラスサビは 1 番と同じ旋律）。覚えられるのはくり返すから
- 和声は J-POP の定番：A メロ＝カノン進行、B メロ＝IV–V–iii–vi で持ち上げる、サビ＝王道進行（IV–V–iii–vi）、C メロ＝vi–IV–V–I から ♭VI–♭VII
- 伴奏はメロディごとに型を変える：A＝分散和音、B＝刻んで持ち上げる、サビ＝オクターブの低音と 3-3-2 の和音、落ちサビ＝伸ばす和音だけ
- 物語（story.py）は、短調か長調か（短調の物語は vi から始まり vi で終わる）と、画面に出す場面の一文に使う
"""
from __future__ import annotations

import random

from .theory import MAJOR, Chord, key_name, realize

# (part, 小節, エネルギー始め, 終わり, 和声, 旋律, 伴奏, 転調（半音）)
PLAN = [
    ("intro", 4, .35, .42, "hook", "hook", "intro", 0),
    ("A", 8, .22, .28, "A", "A", "verse", 0),
    ("A'", 8, .28, .36, "A", "A2", "verse", 0),
    ("B", 8, .42, .68, "B", "B", "pre", 0),
    ("S", 16, .78, .88, "S", "S", "chorus", 0),
    ("inter", 4, .48, .38, "hook", "hook", "intro", 0),
    ("A", 8, .3, .36, "A", "A", "verse2", 0),
    ("B", 8, .46, .72, "B", "B", "pre", 0),
    ("S", 16, .82, .92, "S", "S", "chorus", 0),
    ("C", 8, .42, .62, "C", "C", "bridge", 0),
    ("Sq", 8, .18, .32, "Sq", "Sq", "quiet", 0),
    ("S'", 16, .92, 1.0, "S", "S", "chorus", 1),
    ("outro", 4, .4, .06, "end", "hook", "outro", 1),
]
PART_NAMES = {"A": "Aメロ", "A'": "Aメロ′", "B": "Bメロ", "S": "サビ", "S'": "ラスサビ", "Sq": "落ちサビ",
              "C": "Cメロ", "inter": "間奏", "intro": "イントロ", "outro": "アウトロ"}

M, N, D, S4 = "maj", "min", "dom", "sus"
# 長調の主音からの (半音, 和音の種類, 低音)。1 小節に 1 和音
PROG_MAJOR = {
    "A": [(0, M, None), (7, M, 11), (9, N, None), (4, N, None), (5, M, None), (0, M, 4), (2, N, None), (7, S4, None)],
    "B": [(5, M, None), (7, M, None), (4, N, None), (9, N, None), (5, M, None), (7, M, None), (5, M, None), (7, D, None)],
    "S": [(5, "maj7", None), (7, M, None), (4, N, None), (9, N, None), (5, "maj7", None), (7, M, None), (0, M, None), (0, M, None),
          (5, "maj7", None), (7, M, None), (4, N, None), (9, N, None), (2, N, None), (7, S4, None), (0, M, None), (0, M, None)],
    "C": [(9, N, None), (5, M, None), (7, M, None), (0, M, None), (9, N, None), (5, M, None), (8, M, None), (10, M, None)],
}
# 短調の物語：同じ平行長調の和音で、vi から始めて vi で終わる
PROG_MINOR = {
    "A": [(9, N, None), (5, M, None), (7, M, None), (0, M, None), (9, N, None), (5, M, None), (2, N, None), (4, D, None)],
    "B": [(5, M, None), (7, M, None), (4, N, None), (9, N, None), (2, N, None), (0, M, 4), (5, M, None), (7, D, None)],
    "S": [(5, "maj7", None), (7, M, None), (4, N, None), (9, N, None), (5, "maj7", None), (7, M, None), (9, N, None), (9, N, None),
          (5, "maj7", None), (7, M, None), (4, N, None), (9, N, None), (2, N, None), (4, D, None), (9, N, None), (9, N, None)],
    "C": [(5, M, None), (7, M, None), (0, M, None), (9, N, None), (5, M, None), (7, M, None), (8, M, None), (10, M, None)],
}
# 旋律の音域（主音からの音階の度数。0 = 主音）
RANGE = {"A": (-1, 7), "A2": (-1, 8), "B": (1, 9), "S": (0, 11), "C": (2, 9)}

# サビのフック（2 小節）の型：(拍, 長さ, 役)。役は SongWriter._hook。どれも低い所から山へ跳び、順次で降りる
_HOOKS = [
    [(0, .5, "L"), (.5, 1.5, "P"), (2, .5, "d"), (2.5, .5, "d"), (3, 1, "c"), (4, .5, "u"), (4.5, .5, "d"), (5, 2.5, "c")],
    [(0, 1.5, "P"), (1.5, .5, "d"), (2, 1, "D"), (3, .5, "u"), (3.5, .5, "d"), (4, .5, "L"), (4.5, 1, "P"), (5.5, 2, "c")],
    [(0, .5, "L"), (.5, .5, "u"), (1, 1.5, "P"), (2.5, .5, "d"), (3, 1, "d"), (4, 1, "D"), (5, .5, "u"), (5.5, 2, "c")],
    [(0, 1, "L"), (1, 1, "P"), (2, .5, "r"), (2.5, .5, "d"), (3, 1, "D"), (4, 1.5, "u"), (5.5, .5, "d"), (6, 1.5, "c")],
]
# サビの終わり（2 小節）：いちばん上まで登って、終わりの音（T）へ降りる
_CLIMB = [
    [(0, .5, "u"), (.5, .5, "u"), (1, 1.5, "U"), (2.5, .5, "d"), (3, 1, "d"), (4, 3.5, "T")],
    [(0, 1, "L"), (1, 1.5, "U"), (2.5, .5, "d"), (3, .5, "d"), (3.5, .5, "d"), (4, 3.5, "T")],
    [(0, .5, "L"), (.5, .5, "u"), (1, .5, "u"), (1.5, 1.5, "U"), (3, 1, "d"), (4, 3.5, "T")],
]


def deg_pitch(d: int, base: int) -> int:
    return base + 12 * (d // 7) + MAJOR[d % 7]


def _chord_degs(c: Chord, base: int, lo: int, hi: int) -> list[int]:
    return [d for d in range(lo - 3, hi + 4) if deg_pitch(d, base) % 12 in c.core_pcs]


def _snap(d: int, c: Chord, base: int, lo: int, hi: int) -> int:
    cands = [x for x in _chord_degs(c, base, lo, hi) if lo <= x <= hi] or _chord_degs(c, base, lo, hi)
    return min(cands, key=lambda x: (abs(x - d), x < d)) if cands else d


# ------------------------------------------------------------------ 歌のリズム
# 1 小節目（言葉を並べる）と 2 小節目（伸ばして息つぎ）。拍は 4/4、(拍, 長さ)
_R1 = {
    "verse": [
        [(0.5, .5), (1, .5), (1.5, .5), (2, .5), (2.5, .5), (3, 1)],
        [(0, .5), (0.5, .5), (1, 1), (2, .5), (2.5, .5), (3, .5), (3.5, .5)],
        [(0.5, .5), (1, .5), (1.5, 1), (2.5, .5), (3, .5), (3.5, .5)],
        [(0, .75), (0.75, .25), (1, .5), (1.5, .5), (2, 1), (3, .5), (3.5, .5)],
    ],
    "chorus": [
        [(0, 1.5), (1.5, .5), (2, .5), (2.5, 1.5)],
        [(0, 1), (1, .5), (1.5, 1), (2.5, .5), (3, 1)],
        [(0, .5), (0.5, 1), (1.5, .5), (2, 1.5), (3.5, .5)],
    ],
}
_R2 = {
    "verse": [
        [(0, .5), (0.5, .5), (1, 2.5)],
        [(0, .5), (0.5, .5), (1, .5), (1.5, 2)],
        [(0, 1), (1, .5), (1.5, 2)],
    ],
    "chorus": [
        [(0, .5), (0.5, .5), (1, 2.5)],
        [(0, 1), (1, 2.5)],
        [(0, .5), (0.5, 1), (1.5, 2)],
    ],
}


class SongWriter:
    def __init__(self, rng: random.Random, tonic: int, minor: bool, bpm: float, color: float):
        self.rng = rng
        self.minor = minor
        self.major_tonic = (tonic + 3) % 12 if minor else tonic      # 和音・旋律は平行長調の度数で
        self.key_tonic = tonic
        self.bpm = bpm
        self.color = min(0.5, color)         # #11 などの濃い響きは歌の伴奏には甘すぎるので、add9・maj7 まで
        # 旋律の家（終止する音の度数）：長調は主音（0）、短調は vi（-2）。音域は家からの度数（RANGE）
        self.home = -2 if minor else 0
        # 主音の高さ：家の音（短調は vi）が 55〜66 に来るように（サビの最高音が 85 くらいまで）。
        # 短調を 52〜63 に下げていたときは、サビの山が F♯4 あたりにしか届かなかった
        self.base = next(q for q in range(55, 67) if q % 12 == tonic) + (3 if minor else 0)
        self.prog = PROG_MINOR if minor else PROG_MAJOR
        self.chords: dict[str, list[Chord]] = {}
        for k, specs in self.prog.items():
            self.chords[k] = [self._chord(s) for s in specs]
        self.mel: dict[str, list[tuple[float, float, int]]] = {}
        self._compose_melodies()

    def _chord(self, spec) -> Chord:
        c = realize(spec, self.major_tonic, self.color, self.rng)
        if c.name == "maj7#11":                 # #11 は歌の伴奏には濃すぎる
            c = realize(spec, self.major_tonic, 0.0, self.rng, force_family="maj7")
        return c

    # ----------------------------------------------------------- 旋律を先に作る
    def _phrase(self, r1, r2, chords, start: int, lo: int, hi: int, end: str, shape: str) -> list:
        """2 小節のフレーズ（拍, 長さ, 度数）。end：tonic（主音の和音の音で終止）/ half（問いかけで止める）/ open（和音の音）。
        骨組み（強拍と長い音）を先に「形」に沿って和音の音へ置き、そのあいだを順次進行・隣の音・同じ音でつなぐ
        （前は 1 音ずつ ±1〜2 度で歩かせていて、3 度の中を行ったり来たりするだけの旋律になった）。"""
        rng = self.rng
        h = self.home
        rhythm = [(b, du) for b, du in r1] + [(4 + b, du) for b, du in r2]
        n = len(rhythm)
        span = rng.choice([4, 5, 5, 6]) + (1 if hi - lo >= 7 and start >= h + 6 else 0)
        anchors = [k for k, (b, du) in enumerate(rhythm) if k == 0 or k == n - 1 or b % 2 == 0 or du >= 1]
        degs: dict[int, int] = {}
        for k in anchors:
            b, du = rhythm[k]
            c = chords[0] if b < 4 else chords[1]
            x = rhythm[k][0] / 8
            tgt = {"rise": start + span * x, "arch": start + span * (1 - abs(1 - 2 * x)) - 1.5 * x,
                   "fall": start + 2 - span * x}[shape]
            if k == n - 1:
                goal = {"tonic": (h, h + 2, h + 4), "half": (h + 4, h + 1, h + 6)}.get(end)
                cands = [x for x in _chord_degs(c, self.base, lo, hi) if lo <= x <= hi
                         and (goal is None or (x - h) % 7 in {(g - h) % 7 for g in goal})]
                cands = cands or [x for x in _chord_degs(c, self.base, lo, hi) if lo <= x <= hi]
            else:
                cands = [x for x in _chord_degs(c, self.base, lo, hi) if lo <= x <= hi]
            last = degs[anchors[anchors.index(k) - 1]] if anchors.index(k) > 0 else None
            # 前の骨組みと同じ音は避ける（同じ高さの連打ばかりになった）
            d = min(cands, key=lambda x: abs(x - tgt) + rng.random() * 0.8 + (1.6 if x == last else 0.0)) \
                if cands else round(tgt)
            degs[k] = d
        out = []
        prev = degs[0]
        for k, (b, du) in enumerate(rhythm):
            if k in degs:
                d = degs[k]
            else:
                nx = next(j for j in anchors if j > k)
                dn = degs[nx]
                gap = dn - prev
                if abs(gap) >= 4 and rng.random() < 0.5:
                    d = prev + (2 if gap > 0 else -2)            # 遠ければ 3 度で跳ぶ
                elif abs(gap) >= 2:
                    d = prev + (1 if gap > 0 else -1)            # 次の骨組みの音へ順に進む
                elif gap == 0:
                    d = prev + rng.choice([1, -1, 1, 0])         # 隣の音へ寄ってから戻る
                else:
                    d = prev + rng.choice([0, gap, -gap])        # 同じ音（言葉を並べる）・先取り・逆へ
                d = max(lo, min(hi, d))
            out.append((b, du, d))
            prev = d
        return out

    def _resnap(self, ph: list, chords, lo: int, hi: int, shift: int = 0) -> list:
        """同じ動機を別の和音の上でくり返す：度数を保ち、強拍だけ和音の音へ寄せる。"""
        out = []
        for b, du, d in ph:
            d += shift
            c = chords[0] if b < 4 else chords[1]
            if b % 2 == 0 or du >= 1:
                d = _snap(d, c, self.base, lo - 1, hi + 1)
            out.append((b, du, d))
        return out

    def _block8(self, key: str, chords: list[Chord], style: str, start: int, last_end: str) -> list:
        """8 小節 = 動機 a → 答え a′ → 動機 a（ずらして）→ 終止 b。"""
        rng = self.rng
        lo, hi = (x + self.home for x in RANGE[key])
        r1 = rng.choice(_R1[style])
        r2a, r2b = rng.sample(_R2[style], 2)
        a = self._phrase(r1, r2a, chords[0:2], start, lo, hi, "open", "arch")
        # 答え：同じ 1 小節目、2 小節目は伸ばす音を変える（問いかけで止める）
        a2 = [x for x in self._resnap(a, chords[2:4], lo, hi) if x[0] < 4]
        a2 += [(b, du, d) for b, du, d in self._phrase(r1, r2b, chords[2:4], a2[-1][2] if a2 else start, lo, hi,
                                                         "half", "fall") if b >= 4]
        a3 = self._resnap(a, chords[4:6], lo, hi, shift=1 if style == "chorus" else 0)
        r1b = rng.choice(_R1[style])
        b = self._phrase(r1b, rng.choice(_R2[style]), chords[6:8], a3[-1][2], lo, hi, last_end, "rise" if last_end == "half" else "fall")
        out = []
        for i, ph in enumerate((a, a2, a3, b)):
            out += [(bt + 8 * i, du, d) for bt, du, d in ph]
        return out

    def _compose_melodies(self) -> None:
        rng = self.rng
        ch = self.chords
        h = self.home
        self.mel["A"] = self._block8("A", ch["A"], "verse", h + rng.choice([0, 2]), "tonic")
        # A′：同じ前半、後半を高めにして B へ渡す
        a2 = [x for x in self.mel["A"] if x[0] < 16]
        a2 += [(b, du, d) for b, du, d in self._block8("A2", ch["A"], "verse", h + 3, "half") if b >= 16]
        self.mel["A2"] = a2
        self.mel["B"] = self._block8("B", ch["B"], "verse", h + rng.choice([2, 4]), "half")
        self.mel["S"] = self._chorus()
        self.mel["C"] = self._block8("C", ch["C"], "verse", h + 4, "half")

    # ----------------------------------------------------------- サビ
    def _ok(self, d: int, c: Chord) -> bool:
        return deg_pitch(d, self.base) % 12 in c.pcs

    def _hook(self, tpl, chords, peak: int, leap: int, prev: int, lo: int, hi: int, end: int | None = None) -> list:
        """型（拍, 長さ, 役）から 2 小節の旋律を作る。役：L＝跳ぶ前の低い音、P＝山、U＝いちばん上、
        u・d＝1 度上・下、D＝3 度下、r＝同じ音、c＝下の和音の音へ降りる、T＝終わりの音（end）。"""
        out = []
        cur = prev
        for b, du, role in tpl:
            c = chords[0] if b < 4 else chords[1]
            if role == "P":
                d = _snap(peak, c, self.base, lo, hi)
            elif role == "U":
                # 山より 2〜3 度上（前は山と同じ高さで止まり、いちばん高い所が無かった）
                d = _snap(min(hi, peak + self.rng.choice([2, 3])), c, self.base, peak + 1, hi)
            elif role == "L":
                # 山から 5〜8 度下。山へ跳び上がるための低い音（和音の音）
                cands = [x for x in _chord_degs(c, self.base, lo, hi) if lo <= x <= peak - leap + 1]
                d = max(cands) if cands else max(lo, peak - leap)
            elif role == "T":
                d = end if end is not None else _snap(cur, c, self.base, lo, hi)
            elif role == "c":
                cands = [x for x in _chord_degs(c, self.base, lo, hi) if lo <= x < cur]
                d = max(cands) if cands else _snap(cur, c, self.base, lo, hi)
            else:
                d = cur + {"u": 1, "d": -1, "D": -2, "r": 0}[role]
                if (b % 2 == 0 or du >= 1) and not self._ok(d, c):
                    d = _snap(d, c, self.base, lo, hi)
            d = max(lo, min(hi, d))
            out.append((b, du, d))
            cur = d
        return out

    def _keep(self, ph: list, chords, lo: int, hi: int, shift: int = 0) -> list:
        """同じ動機を別の和音の上で：高さはそのまま（覚えられるのは同じ高さで戻るから）。
        強拍・長い音が和音に無い音のときだけ、いちばん近い和音の音へ寄せる。"""
        out = []
        for b, du, d in ph:
            d += shift
            c = chords[0] if b < 4 else chords[1]
            if (b % 2 == 0 or du >= 1) and not self._ok(d, c):
                d = _snap(d, c, self.base, lo - 1, hi + 1)
            out.append((b, du, max(lo, min(hi, d))))
        return out

    def _chorus(self) -> list:
        """16 小節のサビ。A・B メロより 1 オクターブ近く広く、跳躍で山へ上がって順次で降りる。
        前は一般の 2 小節フレーズ（_phrase）で作っていて、音域の真ん中 80% が 5 半音しかなく（A メロより狭い）、
        5 半音以上の跳躍は 6%。参考にした歌（Song of Memento）のサビは 9〜17 半音・跳躍 30〜57%。

          1–2 フック a（跳び上がって山、降りる）  3–4 a を 1 度下へずらす（ゼクエンツ）
          5–6 a をそのまま                    7–8 上へ登ってから 3 度（開いて終わる）
          9–14 1–6 と同じ                     15–16 いちばん高い音まで上がって、上の家の音で終止"""
        rng = self.rng
        ch = self.chords["S"]
        h = self.home
        lo, hi = h + RANGE["S"][0], h + RANGE["S"][1]
        peak = h + rng.choice([7, 7, 8])
        leap = rng.choice([4, 5, 5, 7])
        tpl = rng.choice(_HOOKS)
        a = self._hook(tpl, ch[0:2], peak, leap, h + 4, lo, hi)
        a2 = self._keep(a, ch[2:4], lo, hi, shift=-1)
        a3 = self._keep(a, ch[4:6], lo, hi)
        b = self._hook(rng.choice(_CLIMB), ch[6:8], peak, leap, a3[-1][2], lo, hi,
                       end=_snap(h + 4, ch[7], self.base, lo, hi))
        half = []
        for i, ph in enumerate((a, a2, a3, b)):
            half += [(bt + 8 * i, du, d) for bt, du, d in ph]
        second = [(bt + 32, du, d) for bt, du, d in half if bt < 16]
        second += [(bt + 48, du, d) for bt, du, d in self._keep(a, ch[12:14], lo, hi)]
        top = self._hook(rng.choice(_CLIMB), ch[14:16], peak, leap, second[-1][2], lo, hi,
                         end=_snap(h + 7, ch[15], self.base, lo, hi))
        second += [(bt + 56, du, d) for bt, du, d in top]
        return half + second

    # ------------------------------------------------------------ セクション
    def section(self, idx: int) -> dict:
        part, bars, e0, e1, harm, mel, acc, up = PLAN[idx]
        if harm == "hook":
            chords = self.chords["S"][:4]
        elif harm == "end":
            chords = self.chords["S"][:2] + self.chords["S"][14:16]
        elif harm == "Sq":
            chords = self.chords["S"][:8]
        else:
            chords = self.chords[harm]
        chords = (chords * 4)[:bars]
        if mel == "hook":
            m = [x for x in self.mel["S"] if x[0] < 16]
        elif mel == "Sq":
            m = [x for x in self.mel["S"] if x[0] < 32]
        else:
            m = self.mel[mel]
        # 転調：ラスサビの前の小節（落ちサビの最後）を、上がった先の V にする
        nxt_up = PLAN[idx + 1][7] if idx + 1 < len(PLAN) else up
        if nxt_up != up:
            chords = chords[:-1] + [realize((7 + nxt_up - up, D, None), self.major_tonic, 0.0, self.rng)]
        evs = []
        ebar = [e0 + (e1 - e0) * i / max(1, bars - 1) for i in range(bars)]
        evs += self._accomp(acc, chords, ebar, m, part)
        evs += self._melody(m, ebar, acc)
        return {"part": part, "bars": bars, "chords": chords, "evs": evs, "ebar": ebar, "up": up}

    def _melody(self, m: list, ebar: list, acc: str) -> list:
        out = []
        n = len(m)
        for k, (b, du, d) in enumerate(m):
            bar = min(int(b // 4), len(ebar) - 1)
            e = ebar[bar]
            q = deg_pitch(d, self.base)
            nxt = m[k + 1][0] if k + 1 < n else b + du
            # 次の音まで伸ばす（フレーズの最後の長い音は書いた長さで切って息つぎ）
            dur = min(du, nxt - b) if du < 1.5 else du
            v = 50 + 44 * e + (6 if b % 4 == 0 else 0) + (4 if du >= 1.5 else 0)
            if acc == "quiet":
                v -= 6
            out.append((b, dur * 0.97, q, v, "mel", 0.0))
            if acc in ("chorus",) and e >= 0.75 and q - 12 >= 55:
                out.append((b, dur * 0.95, q - 12, v - 14, "rh", 0.0))     # サビはオクターブで歌う
        return out

    def _bass(self, c: Chord) -> int:
        cands = [q for q in range(36, 49) if q % 12 == c.bass]
        return cands[0]

    def _accomp(self, kind: str, chords: list[Chord], ebar: list, m: list, part: str) -> list:
        out = []
        # 伴奏の上の端：旋律の低い方（下から 15%）の 3 半音下。いちばん低い音で決めると、サビの跳ぶ前の短い低い音に
        # 引きずられて和音が濁る高さまで下がった
        ps = sorted(deg_pitch(d, self.base) for _, _, d in m) or [64]
        top = max(60, min(ps[len(ps) * 15 // 100] - 3, 71))
        for bar, c in enumerate(chords):
            o = bar * 4
            e = ebar[bar]
            v = 32 + 42 * e
            bass = self._bass(c)
            tones = [q for q in range(bass + 7, top) if q % 12 in c.core_pcs]
            tones = tones[:5] or [bass + 12]
            voic = [q for q in range(max(bass + 12, top - 12), top) if q % 12 in c.pcs][-3:] or tones[-3:]
            if kind in ("verse", "verse2", "intro", "outro"):
                # 分散和音：低音から 8 分で上って戻る
                path = [bass] + tones[:3]
                pat = [0, 1, 2, 3, 2, 1, 2, 3] if len(path) >= 4 else [0, 1, 0, 1, 0, 1, 0, 1]
                for i, k in enumerate(pat):
                    out.append((o + i * .5, 4 - i * .5, path[k % len(path)], v - 4 + (6 if i == 0 else 0), "lh", 0.0))
                if kind == "verse2":
                    for bt in (1, 3):
                        for q in voic[-2:]:
                            out.append((o + bt, .8, q, v - 10, "rh", 0.0))
                if kind == "outro" and bar == len(chords) - 1:
                    out = [x for x in out if x[0] < o]
                    for k, q in enumerate([bass - 12 if bass - 12 >= 28 else bass, bass] + tones[:4]):
                        out.append((o, 6, q, v - 2, "lh", 0.06 * k))
            elif kind == "pre":
                # 刻んで持ち上げる：低音を 4 分、和音を 8 分の裏で。最後の小節は 8 分で詰めて、最後の拍で止める
                last = bar == len(chords) - 1
                for bt in range(4):
                    out.append((o + bt, 1, bass, v + (4 if bt == 0 else 0), "lh", 0.0))
                    if not (last and bt == 3):
                        for q in voic:
                            out.append((o + bt + .5, .45, q, v - 6, "rh", 0.0))
                    if last and bt < 3:
                        for q in voic:
                            out.append((o + bt, .45, q, v - 2 + 4 * bt, "rh", 0.0))
            elif kind == "chorus":
                # オクターブの低音と、3-3-2（1・2 拍裏・4 拍）の和音。低音のあいだは 8 分の分散
                lo = bass - 12 if bass - 12 >= 28 else bass
                out.append((o, 4, lo, v + 8, "lh", 0.0))
                out.append((o, 4, bass, v + 4, "lh", 0.0))
                for i, k in enumerate([0, 1, 2, 1, 0, 1, 2, 1]):
                    if i % 2:
                        out.append((o + i * .5, .5, tones[k % len(tones)], v - 8, "lh", 0.0))
                for bt in (0, 1.5, 3):
                    for q in voic:
                        out.append((o + bt, 1.4 if bt < 3 else 1, q, v - 2 + (4 if bt == 0 else 0), "rh", 0.0))
                if bar == 0 and part in ("S", "S'"):
                    # サビの頭の一打：いちばん低いオクターブ
                    if lo - 12 >= 21:
                        out.append((o, 6, lo - 12, v + 10, "lh", 0.0))
            elif kind == "bridge":
                # C メロ：和音を置いて伸ばす。後半は 8 分の分散を足して上げていく
                out.append((o, 4, bass, v, "lh", 0.0))
                for k, q in enumerate(voic):
                    out.append((o, 4, q, v - 6, "rh", 0.015 * k))
                if bar >= 4:
                    for i, k in enumerate([0, 1, 2, 3, 2, 1, 2, 3]):
                        out.append((o + i * .5, .5, ([bass] + tones)[k % (len(tones) + 1)], v - 8, "lh", 0.0))
            elif kind == "quiet":
                # 落ちサビ：伸ばす和音だけ
                out.append((o, 4, bass, v, "lh", 0.0))
                for k, q in enumerate(voic):
                    out.append((o, 4, q, v - 8, "rh", 0.02 * k))
        return out


def build(rng: random.Random, tonic: int, minor: bool, bpm: float, color: float) -> SongWriter:
    return SongWriter(rng, tonic, minor, bpm, color)


def label_key(w: SongWriter, up: int) -> str:
    t = (w.key_tonic + up) % 12
    return key_name(t, w.minor)
