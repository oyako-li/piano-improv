"""即興の作曲エンジン。

1 曲 = いくつかのセクション（intro / A / B / S（サビ）/ A' / outro）。曲ごとに調・拍子・テンポ・動機を決め、
セクションごとに和声・伴奏・旋律をその場で作る。出力は秒単位の音符列。

曲の形（起承転結）は、セクションごとのエネルギー（0..1）で作る。起（A）は静かに、承（A'）で少し厚く、
転（B）で盛り上げていき、サビ（S）が頂点。結で A の主題を強く戻してから引いていく。
エネルギーは強さ・伴奏の厚さ・旋律の音域と細かさに効き、セクションの中でも小節ごとに次へ向けて上げ下げする。
どれだけ盛り上げるかは好みの drama（0 なら平らに流れる）。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable

from .style import Style
from .theory import (Chord, choose_template, chord_scale_pcs, key_name, nearest_with_pc, realize,
                     scale_pcs)

PIECE_PARAMS = ("tempo", "triple", "darkness", "impressionism", "drama")

# (セクション, 始めのエネルギー, 終わりのエネルギー)。tools/form_stats.py で参考の録音と弧を比べて決めた
PLANS: list[list[tuple[str, float, float]]] = [
    # 起 承 転 サビ 結（主題を強く戻す）
    [("intro", .15, .2), ("A", .25, .35), ("A'", .35, .5), ("B", .5, .8), ("S", .85, 1.0),
     ("A'", .8, .55), ("outro", .35, .05)],
    # サビを 2 回（間に A を挟む）
    [("intro", .15, .2), ("A", .25, .4), ("B", .45, .75), ("S", .85, .95), ("A'", .55, .5),
     ("S", .85, 1.0), ("outro", .4, .05)],
    # サビを続けて 2 回（2 回目はもう一段上げる）
    [("intro", .15, .2), ("A", .25, .35), ("A'", .35, .5), ("B", .5, .8), ("S", .8, .9),
     ("S'", .9, 1.0), ("outro", .4, .05)],
    # 短い形（サビなし。B を山にする）
    [("intro", .15, .2), ("A", .25, .4), ("B", .5, .9), ("A'", .75, .5), ("outro", .35, .05)],
]
# 「組み立てる」曲（form="build"）：約 5 分で、何もない所から層を足して組み上げる。
# 参考の録音（壮大な曲。tools は使わず音量の推移を 10 秒ごとに測った）の形：
#   0→37%：ひとつの音形から少しずつ足して最初の山へ / 一度ほとんど消える / 47→84%：もっと大きく組み直して頂点 / 引いて終わる
# 和声は 1 つの進行を最後まで繰り返し（転調しない）、厚みは層の数で出す（_build_bar）
BUILD_SECONDS = 300.0
# 組み立てる曲で繰り返す 4 和音：王道の I–V–vi–IV。場面の気持ちで回し方を変える（同じ 4 和音なので、曲としては 1 つの進行のまま）。
# アサヒ音楽教室「1 曲を作る 7 ステップ」の回し方：C–G–Am–F / Am–F–C–G（切なさを強める）/ F–G–C–Am / C–Am–F–G（柔らかく優しい）
# 長調の主音からの半音。短調の曲は、同じ 4 和音を短調の主音から見る（平行長調の主音 = 短調の主音 + 3）
_I, _V, _vi, _IV = (0, "maj", None), (7, "maj", None), (9, "min", None), (5, "maj", None)
ROTATIONS = {
    "hope": [_I, _V, _vi, _IV],
    "sad": [_vi, _IV, _I, _V],
    "tense": [_IV, _V, _I, _vi],
    "calm": [_I, _vi, _IV, _V],
}


def rotation(mood: str, minor: bool) -> list[tuple]:
    loop = ROTATIONS.get(mood, ROTATIONS["hope"])
    return [((off + 3) % 12 if minor else off, q, b) for off, q, b in loop]


# 場面の性格（物語の場面ごとに LLM が選ぶ。story.CHARS）。同じ 4 和音の回し方だけでは、どの物語もバラードに聞こえたので、
# 場面ごとに 和声・長短（同じ主音の長調 / 短調に切り替える）・伴奏の型・テンポ・音域・旋律の細かさ を変える。
#   prog … 主音からの (半音, 和音の種類, 低音)。4 和音を場面の間くり返す / mode … "major" / "minor"（同じ主音で）。
#          前からの 4 つの mood は prog・mode が無く、ROTATIONS の回し方を曲の長短のまま使う
#   tex  … 伴奏の型（_build_bar）：ost 8 分の音形 / sway 子守歌 / chorale 和音を置く / march 跳ねる刻み /
#          pulse 低音の連打 / sparse 低音と高い音がひとつ / flow 広いアルペジオ
#   color … 和音の色の濃さ（9th・11th・#11。無ければ好みのまま） / tempo … テンポの倍率 / reg … 旋律の高さ（半音） / dens … 旋律の細かさに足す / stacc … 旋律を短く切る / rub … 揺れの倍率
_m, _n = "maj", "min"
CHARACTERS: dict[str, dict] = {
    # 前からの 4 つ（mood。物語に char が無いときはこちら）：和音は ROTATIONS の回し方、伴奏は 8 分の音形
    **{m: dict(prog=None, mode=None, tex="ost", tempo=1.0, reg=0) for m in ROTATIONS},
    # 場面の性格
    "peaceful": dict(color=0.3, prog=[(0, _m, None), (5, _m, 0), (0, _m, None), (7, "sus", None)], mode="major", tex="sway",
                     tempo=0.95, reg=2, dens=-0.1),
    "warm":     dict(prog=[(0, _m, None), (4, _n, None), (5, _m, None), (7, "dom", None)], mode="major", tex="flow",
                     tempo=1.0, reg=0),
    "playful":  dict(color=0.2, prog=[(0, _m, None), (9, _n, None), (2, _n, None), (7, "dom", None)], mode="major", tex="march",
                     tempo=1.15, reg=3, dens=0.15, stacc=True, rub=0.1),
    "lonely":   dict(color=0.4, prog=[(0, _n, None), (8, "maj7", None), (0, _n, None), (8, "maj7", None)], mode="minor", tex="sparse",
                     tempo=0.88, reg=-2, dens=-0.25, rub=1.0),
    "despair":  dict(color=0.1, prog=[(0, _n, None), (5, _n, None), (7, "dom", None), (0, _n, None)], mode="minor", tex="chorale",
                     tempo=0.85, reg=-4, dens=-0.2, rub=0.6),
    "ominous":  dict(color=0.05, prog=[(0, _n, None), (1, _m, 0), (0, _n, None), (11, "dim", 0)], mode="minor", tex="pulse",
                     tempo=0.95, reg=-5, dens=-0.1),
    "battle":   dict(color=0.05, prog=[(0, _n, None), (10, _m, None), (8, _m, None), (7, "dom", None)], mode="minor", tex="pulse",
                     tempo=1.18, reg=-2, dens=0.2),
    "grief":    dict(color=0.15, prog=[(0, _n, None), (8, _m, None), (5, _n, None), (7, "dom", None)], mode="minor", tex="sparse",
                     tempo=0.85, reg=-3, dens=-0.15, rub=0.9),
    "resolve":  dict(color=0.2, prog=[(8, _m, None), (10, _m, None), (0, _m, None), (0, _m, None)], mode="major", tex="march",
                     tempo=1.05, reg=0, dens=0.05),
    "farewell": dict(prog=[(5, "maj7", None), (7, _m, None), (4, _n, None), (9, _n, None)], mode="major", tex="flow",
                     tempo=0.92, reg=1, rub=0.6),
    "prayer":   dict(color=0.15, prog=[(0, _m, None), (5, _m, None), (9, _n, None), (7, "sus", None)], mode="major", tex="chorale",
                     tempo=0.9, reg=0, dens=-0.15, rub=0.5),
}


def character(sc: dict | None) -> dict | None:
    """場面の性格（なければ mood の回し方）。"""
    if not sc:
        return None
    return CHARACTERS.get(sc.get("char") or "") or CHARACTERS.get(sc.get("mood") or "", CHARACTERS["hope"])


CALM = 0.35        # drama = 0 のときのエネルギー（どのセクションもこの高さで平らに流れる）
MAJOR_TONICS = [1, 3, 5, 7, 0, 2, 8, 10]
MINOR_TONICS = [9, 2, 4, 1, 6, 11, 0]


@dataclass
class Note:
    t: float      # 秒（セクション先頭から）
    dur: float    # 秒
    pitch: int
    vel: int
    part: str     # "mel" / "rh" / "lh"


@dataclass
class Section:
    notes: list[Note]
    duration: float
    piece: int
    part: str
    key: str
    meter: int
    bpm: float
    chords: list[str]
    theta: dict[str, float]
    index: int = 0                      # 曲の中で何番目のセクションか
    plan: tuple[str, ...] = ()          # 曲のセクションの並び（画面の進みのバー用）
    title: str = ""                     # 耳コピで弾く曲の題名（part が "cover" のとき）
    story: str = ""                     # 物語の題（組み立てる曲）
    scene: str = ""                     # いまの場面の一文（組み立てる曲）


@dataclass
class _Ev:
    beat: float
    dur: float
    pitch: int
    vel: int
    part: str
    roll: float = 0.0     # 秒。分散和音のずらし


@dataclass
class _Piece:
    no: int
    theta: dict[str, float]
    tonic: int
    minor: bool
    meter: int
    plan: list[tuple[str, float, float]]
    templates: dict[str, list] = field(default_factory=dict)
    motifs: dict[str, tuple] = field(default_factory=dict)
    pos: int = 0
    habits: dict | None = None      # 渡した曲の旋律の癖（habits.habits）。寄せている間だけ
    build: bool = False             # 0 から組み立てる曲か（Composer.form == "build"）
    story: dict | None = None       # 物語（story.py）。組み立てる曲だけ
    bars: list = field(default_factory=list)      # セクションごとの小節数（組み立てる曲）
    scenes: list = field(default_factory=list)    # セクションごとの場面（後奏は None）
    song_prog: bool = False         # 渡した曲の進行で弾いているか（そのときは場面で回し方を変えない）
    writer: object = None           # 歌の形の曲（form="song"）：先に作曲した 1 曲（song.SongWriter）


class Composer:
    def __init__(self, sample_piece: Callable[[], dict], sample_section: Callable[[dict], dict],
                 seed: int | None = None, form: str = "classic", stories=None):
        self.rng = random.Random(seed)
        self.form = form                  # "classic"（起承転結）/ "build"（0 から組み立てる）/ "song"（主題歌のような歌の形）
        self.stories = stories            # story.StoryMaker。無ければ手持ちの場面の型から物語を作る
        self._next_minor: bool | None = None   # 次の曲の長短（物語を先に作っておくため、前の曲のうちに決める）
        self.sample_piece = sample_piece
        self.sample_section = sample_section
        self.piece: _Piece | None = None
        self.piece_no = 0
        self.prev_mel = 70
        self.prev_iv = 0                  # 旋律の最後の動き（半音）と、最後に跳んでから何音たったか
        self.since_leap = 9
        self.prev_bass = 43

    # ------------------------------------------------------------------ 曲
    def start_new_piece(self) -> None:
        self.piece = None

    def piece_done(self) -> bool:
        """いまの曲を弾き終えたか（次の next_section で新しい曲になるか）。"""
        return self.piece is None or self.piece.pos >= len(self.piece.plan)

    def wrap_up_piece(self) -> None:
        """いまの曲を早めに締める（次のセクションを終わりにして、その次から新しい曲）。"""
        p = self.piece
        if p is not None and p.pos < len(p.plan) - 1:
            p.pos = len(p.plan) - 1

    def _new_piece(self) -> _Piece:
        rng = self.rng
        th = self.sample_piece()
        song = th.pop("_song", None) or {}   # 渡した曲から読んだもの。寄せている間だけ来る
        prog = song.get("progression")       # 進行（harmony.progression）
        minor = rng.random() < th["darkness"]
        if self.form == "song":
            return self._new_song(th, minor)
        build = self.form == "build"
        if build and self._next_minor is not None:
            minor = self._next_minor
        tonic = rng.choice(MINOR_TONICS if minor else MAJOR_TONICS)
        meter = 3 if rng.random() < th["triple"] else 4
        story = None
        if build:
            from . import story as S
            story = self.stories.take(minor) if self.stories else S.make_local(rng, minor)
            if "minor" in story and story["minor"] != minor:     # お題の物語は、長短も物語に合わせる
                minor = story["minor"]
                tonic = rng.choice(MINOR_TONICS if minor else MAJOR_TONICS)
            plan, bars, scenes = story_plan(story, meter, 46 + 50 * th["tempo"])
            self._next_minor = rng.random() < th["darkness"]
            if self.stories:
                self.stories.request(self._next_minor)      # 次の曲の物語を、この曲のあいだに作っておく
        else:
            plan = list(rng.choice(PLANS))
        if prog:
            # 調と長短もその曲に合わせる（進行は主音からの半音なので、長短が違うと別の進行になる）
            tonic, minor = int(prog["tonic"]), bool(prog["minor"])
            th["harmonic_pace"] = 1.0 if prog.get("beats", 8) <= meter * 1.5 else 0.0
        self.piece_no += 1
        p = _Piece(self.piece_no, th, tonic, minor, meter, plan)
        p.habits = song.get("melody")        # 旋律の癖（habits.habits）
        p.templates["A"] = [tuple(x) for x in prog["A"]] if prog else choose_template(minor, th["impressionism"], rng)
        if prog and prog.get("S"):
            p.templates["S"] = [tuple(x) for x in prog["S"]]
        for part in ("B",) if "S" in p.templates else ("B", "S"):
            # サビは頂点なので、足場のはっきりした進行（映画音楽寄り）から選ぶ。印象派寄りの sus だけの進行だと、
            # 3 度がなくどこにも落ち着かなかった
            imp = th["impressionism"] * (0.3 if part == "S" else 1.0)
            p.templates[part] = choose_template(minor, imp, rng)
            for _ in range(12):
                differs = all(p.templates[part] is not p.templates[q] for q in ("A", "B", "S") if q != part and q in p.templates)
                grounded = part != "S" or sum(f == "sus" for _, f, _ in p.templates[part]) * 2 < len(p.templates[part])
                if differs and grounded:
                    break
                p.templates[part] = choose_template(minor, imp, rng)
        p.build = build
        if build:
            p.story, p.bars, p.scenes = story, bars, scenes
            # 1 つの進行を最後まで繰り返す。足場のはっきりした（映画音楽寄りの）進行から
            p.song_prog = bool(prog)
            if not prog:
                p.templates["A"] = rotation("hope", minor)
            for part in ("B", "S"):
                p.templates[part] = p.templates["A"]
            p.templates["B_key"] = (tonic, minor)
            return p
        # B は転調することがある
        p.templates["B_key"] = (tonic, minor)
        if rng.random() < 0.35:
            if rng.random() < th["impressionism"]:
                p.templates["B_key"] = ((tonic + rng.choice([8, 4, 5])) % 12, minor)
            else:
                # 平行調: 短調 → 短3度上の長調、長調 → 短3度下の短調
                p.templates["B_key"] = ((tonic + 3) % 12, False) if minor else ((tonic + 9) % 12, True)
        # 平行調へ移ると長短が変わるので、B の進行は移った先の長短で選び直す（前は元の長短のままで、
        # 「A major」なのに Am の進行を弾き、長調の旋律とぶつかっていた）
        b_minor = p.templates["B_key"][1]
        if b_minor != minor:
            p.templates["B"] = choose_template(b_minor, th["impressionism"], rng)
        return p

    def _new_song(self, th: dict, minor: bool) -> _Piece:
        """歌の形の曲：物語で長短を決め、1 曲ぶんの和声と旋律を先に作る（song.py）。"""
        from . import song as SG
        from . import story as S
        rng = self.rng
        if self._next_minor is not None:
            minor = self._next_minor
        story = self.stories.take(minor) if self.stories else S.make_local(rng, minor)
        if "minor" in story:
            minor = story["minor"]
        tonic = rng.choice(MINOR_TONICS if minor else MAJOR_TONICS)
        bpm = round(78 + 18 * th["tempo"])          # 主題歌のバラードの速さ（♩=78〜96）
        self.piece_no += 1
        p = _Piece(self.piece_no, th, tonic, minor, 4, [(x[0], x[2], x[3]) for x in SG.PLAN])
        p.story = story
        p.writer = SG.build(rng, tonic, minor, bpm, min(0.7, th["color"]))
        self._next_minor = rng.random() < th["darkness"]
        if self.stories:
            self.stories.request(self._next_minor)
        return p

    def _song_section(self, p: _Piece) -> Section:
        from .song import PLAN, label_key
        w = p.writer
        i = p.pos
        p.pos += 1
        th = self.sample_section(p.theta)
        d = w.section(i)
        bars, up, part = d["bars"], d["up"], d["part"]
        rng = self.rng
        spb = 60.0 / w.bpm
        factors = []
        for bar in range(bars):
            f = 1.0 + rng.gauss(0, 0.006)
            if bar == bars - 1:
                f += 0.08 if part == "B" else 0.03       # サビの前で少し息をためる
            if part == "outro":
                f += 0.1 * bar
            factors.append(f)
        cum = [0.0]
        for f in factors:
            cum.append(cum[-1] + 4 * spb * f)

        def sec(beat: float) -> float:
            bar = min(int(beat // 4), bars - 1)
            return cum[bar] + (beat - bar * 4) * spb * factors[bar]
        notes = []
        for b, du, q, v, prt, roll in d["evs"]:
            t0 = sec(b) + roll + rng.gauss(0, 0.004) - (0.01 if prt == "mel" else 0.0)
            t1 = sec(min(b + du, bars * 4)) + max(0.0, b + du - bars * 4) * spb
            notes.append(Note(max(0.0, t0), max(0.08, t1 - t0), q + up, max(12, min(115, int(v))), prt))
        notes = _fix_overlaps(notes)
        labels = [Chord((c.root + up) % 12, c.intervals, (c.bass + up) % 12, c.name).label() for c in d["chords"]]
        out = Section(notes, cum[-1] + (3.0 if part == "outro" else 0.0), p.no, part, label_key(w, up), 4, w.bpm,
                      labels, th)
        out.index, out.plan = i, tuple(x[0] for x in PLAN)
        sc = p.story.get("scenes") or []
        if sc:
            out.story = p.story.get("title", "")
            out.scene = sc[round(i * (len(sc) - 1) / (len(PLAN) - 1))]["text"]
        return out

    def next_section(self) -> Section:
        if self.piece is None or self.piece.pos >= len(self.piece.plan):
            self.piece = self._new_piece()
        p = self.piece
        if p.writer is not None:
            return self._song_section(p)
        part, e0, e1 = p.plan[p.pos]
        before_outro = p.pos == len(p.plan) - 2
        p.pos += 1
        th = self.sample_section(p.theta)
        g = th.get("drama", 0.6)
        if p.build:
            g = 1.0                   # 組み立てる曲は、物語の盛り上がりをそのまま使う
        energy = (CALM + (e0 - CALM) * g, CALM + (e1 - CALM) * g)
        sec = self._compose(p, part, th, cadence=before_outro or part == "outro", energy=energy)
        sec.index, sec.plan = p.pos - 1, tuple(x[0] for x in p.plan)
        if p.build and p.story:
            sc = p.scenes[p.pos - 1]
            sec.story = p.story["title"]
            sec.scene = sc["text"] if sc else ""
        return sec

    # ------------------------------------------------------------ セクション
    def _compose(self, p: _Piece, part: str, th: dict, cadence: bool,
                 energy: tuple[float, float] = (CALM, CALM)) -> Section:
        rng = self.rng
        st = Style(th)
        B = p.meter
        base = part.rstrip("'")
        if base == "B":
            tonic, minor = p.templates["B_key"]
        else:
            tonic, minor = p.tonic, p.minor

        bars = {"intro": 4 if th["space"] > 0.6 else 2, "outro": 3}.get(part, 8)
        # 組み立てる曲：いまの場面と、前後の場面（山場の前の駆け上がり・山場の頭の一打・休みの前の間に使う）
        i = p.pos - 1
        sc = p.scenes[i] if p.build and i < len(p.scenes) else None
        nxt = p.scenes[i + 1] if p.build and i + 1 < len(p.scenes) else None
        prv = p.scenes[i - 1] if p.build and i > 0 else None
        to_climax = bool(sc and nxt and nxt["kind"] == "climax" and sc["kind"] != "climax")
        hit = bool(sc and sc["kind"] == "climax" and not (prv and prv["kind"] == "climax"))
        to_break = bool(sc and nxt and nxt["kind"] == "break")
        if p.build and p.bars and i < len(p.bars):
            bars = p.bars[i]
        ch = character(sc) if not p.song_prog else None
        if ch and ch.get("mode"):
            minor = ch["mode"] == "minor"           # 同じ主音のまま、場面で長調 ↔ 短調を切り替える
        bars_per_chord = 1 if rng.random() < th["harmonic_pace"] else 2
        if p.build:
            # 進行は曲の中で同じ速さで回す（セクションごとに変えると、同じ進行に聞こえない）
            bars_per_chord = p.templates.setdefault("_bpc", 2)
            if base == "S":
                bars_per_chord = 1    # サビは同じ進行を倍の速さで回す（コードの変化を増やしてサビを強める）

        # ---- 和声
        if sc and not p.song_prog:
            # 場面の性格の 4 和音（前からの 4 つの mood は、長調の I–V–vi–IV の回し方。短調では平行長調から見る）
            tpl = ch["prog"] if ch.get("mode") else rotation(sc.get("mood", "hope"), minor)
            n = bars // bars_per_chord
            specs = [tpl[k % len(tpl)] for k in range(n)]
            if cadence:
                specs[-1] = (0, "min" if minor else "maj", None)
        elif part == "intro":
            specs = p.templates["A"][:max(1, bars // bars_per_chord)]
        elif part == "outro":
            sub = (5, "maj7", None) if not minor else (5, "min", None)
            specs = [sub, (0, "min" if minor else "maj", None), (0, "min" if minor else "maj", None)]
            bars_per_chord = 1
        else:
            tpl = p.templates[base]
            n = bars // bars_per_chord
            specs = [tpl[i % len(tpl)] for i in range(n)]
            if cadence:
                specs[-1] = (0, "min" if minor else "maj", None)
        chords: list[Chord] = []
        for s in specs:
            # 暗い・激しい場面は色の薄い和音（三和音・7 の和音）で。9th・#11 の響きは柔らかすぎて、どの場面も甘くなった
            c = realize(s, tonic, ch["color"] if ch and "color" in ch else th["color"], rng)
            chords += [c] * bars_per_chord
        chords = (chords + [chords[-1]] * bars)[:bars]

        # ---- エネルギー（小節ごとに、始め → 終わりへ）
        e0, e1 = energy
        ebar = [e0 + (e1 - e0) * (i / max(1, bars - 1)) for i in range(bars)]
        if to_climax and bars >= 2:
            # 山場の前の 2 小節は、山場の始めの高さへ向けて押し上げる
            ebar[-2] = max(ebar[-2], (ebar[-2] + nxt["e0"]) / 2)
            ebar[-1] = max(ebar[-1], nxt["e0"] - 0.05)
        emid = (e0 + e1) / 2
        lift = round(7 * max(0.0, emid - CALM))          # 盛り上がるほど旋律を高く（最大 +5 くらい）
        if p.build:
            lift = max(-3, round(12 * (emid - CALM)))    # 組み立てる曲は、静かな所は低く、山場は 1 オクターブ近く上へ
        center = st.melody_center + (3 if base == "B" else 0) + lift + (ch.get("reg", 0) if ch else 0)
        acc_v = st.base_velocity - 10
        evs: list[_Ev] = []

        # ---- 伴奏（静かなところは和音を置く、盛り上がるほど流れて厚く）
        pattern = self._pick_pattern(th, B)
        if emid > 0.75 and pattern != "ripple":
            pattern = "arp"
        elif emid < 0.25 and pattern in ("arp", "pulse", "ripple"):
            pattern = "sway" if B == 3 else "block"
        if part == "outro":
            pattern = "block"
        for bar, c in enumerate(chords):
            second = bar > 0 and chords[bar - 1] is c
            if p.build and part != "outro":
                evs += self._build_bar(p, c, bar * B, B, center, acc_v, second, ebar[bar], hit=hit and bar == 0,
                                       tex=ch["tex"] if ch else "ost")
            else:
                evs += self._accomp_bar(c, bar * B, B, pattern, center, acc_v, second, rng, ebar[bar])

        # ---- 旋律
        if part != "intro":
            th_m = th if not (ch and ch.get("dens")) else dict(th, density=min(1.0, max(0.0, th["density"] + ch["dens"])))
            evs += self._melody(p, part, chords, B, center, st, th_m, tonic, minor, cadence, rng, ebar)
        elif th["space"] < 0.5 and rng.random() < 0.5:
            # 前奏で高い音をひとつ置く
            c = chords[-1]
            evs.append(_Ev((bars - 1) * B, B, nearest_with_pc(center + 7, c.core_pcs), st.base_velocity - 4, "mel"))

        if to_climax and bars >= 1:
            # 山場への駆け上がり：最後の小節の 2 拍目からは旋律を止めて、音階を 16 分で上りながら強めていく
            last = (bars - 1) * B
            evs = [e for e in evs if not (e.part == "mel" and e.beat >= last + 1)]
            sc_p = scale_pcs(tonic, minor)
            n_run = (B - 1) * 4
            top = center + 7
            run = [q for q in range(top - 24, top + 1) if q % 12 in sc_p][-n_run:]
            for k, q in enumerate(run):
                evs.append(_Ev(last + 1 + k * 0.25, 0.25, q, acc_v + 6 + round(22 * k / max(1, len(run) - 1)), "rh"))

        if part == "outro":
            # 最後の和音: 低音から旋律の下までを分散で
            c = chords[-1]
            last = bars - 1
            lo = self._bass_pitch(c.bass)
            tones = [lo] + [q for q in range(lo + 7, center + 1) if q % 12 in c.pcs][::2][:6]
            for i, q in enumerate(tones):
                evs.append(_Ev(last * B, B * 1.5, q, acc_v + 2 - i, "lh", roll=0.07 * i))

        # ---- ペダル: 和音が変わるまで響かせる
        changes = [bar * B for bar in range(bars) if bar == 0 or chords[bar] is not chords[bar - 1]] + [bars * B]
        ped = th["pedal"]
        for e in evs:
            nxt = next((c for c in changes if c > e.beat + 1e-6), bars * B)
            if e.part == "lh":
                e.dur = max(e.dur, e.dur + (nxt - e.beat - e.dur) * min(1.0, ped * 1.6))
            else:
                e.dur = max(e.dur, min(nxt - e.beat, e.dur + ped * 1.5))

        if to_break:
            # 休みの前の最後の 1 拍は音を止める（大きいところから、間をおいて静けさへ）
            cut = bars * B - 1
            evs = [e for e in evs if e.beat < cut]
            for e in evs:
                e.dur = min(e.dur, cut - e.beat)

        # ---- 旋律は線にする：次の旋律の音の少しあとで切る（前はペダルで次の音の上まで伸ばしていて、
        # 旋律が響きのかたまりになってにじんでいた）。響かせるのは伴奏
        mel = sorted((e for e in evs if e.part == "mel"), key=lambda e: e.beat)
        for a, b in zip(mel, mel[1:]):
            if b.beat > a.beat:
                a.dur = min(a.dur, b.beat - a.beat + 0.08)
        if ch and ch.get("stacc"):
            for e in mel:                       # 跳ねる場面：旋律を短く切る（長い音は残す）
                if e.dur < 1.5:
                    e.dur = min(e.dur, 0.4)

        # ---- 旋律音（半拍以上）と半音（短9度）でぶつかる伴奏の内声を抜く
        mel_long = [e for e in evs if e.part == "mel" and e.dur >= 0.5]   # 伴奏を厚くしたので半拍以上の音も見る
        # 低音は小節でいちばん低い音（とそのオクターブ上）。前は「その拍でいちばん低い音」としていたので、
        # 1 拍に 1 音のアルペジオでは全部の音が低音扱いになり、旋律とぶつかる内声が残っていた
        bar_bass: dict[int, int] = {}
        for e in evs:
            if e.part == "lh":
                k = int(e.beat // B)
                bar_bass[k] = min(bar_bass.get(k, 127), e.pitch)

        def is_bass(e: _Ev) -> bool:
            low = bar_bass.get(int(e.beat // B), -1)
            return e.pitch in (low, low + 12)
        # 旋律の下に添えた音（オクターブ重ね・和声音）が、伴奏と半音・短 9 度でぶつかるなら入れない
        lh = [e for e in evs if e.part == "lh"]
        evs = [e for e in evs if e.part != "rh" or not any(
            o.beat < e.beat + e.dur and e.beat < o.beat + o.dur and abs(o.pitch - e.pitch) in (1, 13) for o in lh)]
        keep = []
        for e in evs:
            if e.part == "lh" and not is_bass(e) and any(
                    m.beat < e.beat + e.dur and e.beat < m.beat + m.dur
                    and ((m.pitch - e.pitch) in (1, 13) or (e.pitch - m.pitch) == 1) for m in mel_long):
                continue
            keep.append(e)
        evs = keep

        # ---- 強さ：エネルギーで上げ下げする（その小節の高さ。0.35 で今までどおり）
        k_mel, k_acc = (60, 50) if p.build else (34, 30)     # 組み立てる曲は、静か ↔ 山場の差を大きく
        for e in evs:
            eb = ebar[min(int(e.beat // B), bars - 1)]
            e.vel += (eb - CALM) * (k_mel if e.part == "mel" else k_acc)

        # ---- 時間に直す（ルバート）
        # テンポの揺れはフレーズに沿ってなめらかに：ゆっくり動く揺れ ＋ 4 小節の終わりへ向けて少し広げる。
        # （前は小節ごとに独立に揺らしていて、拍がよろけて雑に聞こえた）
        bpm = st.bpm * (ch.get("tempo", 1.0) if ch else 1.0)     # 場面の性格でテンポを変える
        spb = 60.0 / bpm
        factors = []
        drift = 0.0
        rub = th["rubato"] * ((ch.get("rub", 0.3) if ch else 0.3) if p.build and part != "outro" else 1.0)   # 音形で刻む曲は拍を揺らしすぎない
        for bar in range(bars):
            drift = 0.6 * drift + rng.gauss(0, 0.012 * rub)
            f = 1 + drift
            if (bar + 1) % 4 == 0:
                f += 0.08 * rub
            elif (bar + 1) % 4 == 3:
                f += 0.025 * rub
            if part == "outro":
                f += 0.15 * bar + 0.25 * rub * bar
            factors.append(max(0.85, f))
        cum = [0.0]
        for f in factors:
            cum.append(cum[-1] + B * spb * f)

        def sec(beat: float) -> float:
            bar = min(int(beat // B), bars - 1)
            return cum[bar] + (beat - bar * B) * spb * factors[bar]

        # 打鍵のずれ：同じ拍の音はそろえて（拍ごとに同じずれ）、1 音ずつのずれは小さく。旋律は少し先に出す
        # （前は 1 音ずつ独立に ±6〜18ms ずらしていて、和音がばらけて雑に聞こえた）
        beat_off: dict[float, float] = {}
        grp = 0.003 + 0.006 * rub
        notes = []
        for e in evs:
            k = round(e.beat * 4) / 4
            if k not in beat_off:
                beat_off[k] = rng.gauss(0, grp)
            lead = -0.012 if e.part == "mel" else 0.0
            t0 = sec(e.beat) + e.roll + beat_off[k] + lead + rng.gauss(0, 0.003)
            t1 = sec(min(e.beat + e.dur, bars * B)) + max(0.0, e.beat + e.dur - bars * B) * spb + e.roll
            notes.append(Note(max(0.0, t0), max(0.08, t1 - t0), e.pitch,
                              max(12, min(115, int(e.vel))), e.part))
        duration = cum[-1] + (3.0 if part == "outro" else 0.0)
        notes = _fix_overlaps(notes)
        if part == "intro":
            self.prev_mel = center      # 曲の頭だけは中央から。ほかは前のセクションの最後の音から続ける
        return Section(notes, duration, p.no, part, key_name(tonic, minor), B, round(bpm, 1),
                       [c.label() for c in chords], th)

    # ------------------------------------------------------- 組み立てる曲の伴奏
    def _build_bar(self, p: _Piece, c: Chord, start: float, B: int, center: int, v: int,
                   second: bool, e: float, hit: bool = False, tex: str = "ost") -> list[_Ev]:
        """エネルギー e で層を足していく 1 小節。
        - いつも：8 分の音形（曲の頭で 1 つ決めて最後まで使う）。中音域で和音の音をめぐる
        - e ≥ 0.2：和音の低音を伸ばす / e ≥ 0.5：低音を拍ごとに刻む / e ≥ 0.72：低音をオクターブで
        - e ≥ 0.82：音形を 16 分に（上のオクターブと交互）
        旋律はセクションの側で、e が上がるほど高く・細かく・オクターブで重なる。"""
        rng = self.rng
        if "_ost" not in p.motifs:
            p.motifs["_ost"] = rng.choice([
                (0, 2, 1, 2, 0, 2, 1, 2), (0, 1, 2, 1, 3, 1, 2, 1), (0, 2, 3, 2, 1, 2, 3, 2),
                (0, 3, 2, 3, 1, 3, 2, 3), (2, 1, 0, 1, 2, 1, 3, 1)])
        cell = p.motifs["_ost"]
        bass = self._bass_pitch(c.bass) if not second else self.prev_bass
        # 音形の 4 音：旋律の下（center - 4 まで）に収まる、和音の音を下から
        top = min(center - 4, 76)
        tones = []
        for q in range(max(bass + 12, top - 15), top + 1):
            if q % 12 in c.core_pcs and (not tones or q - tones[-1] >= 3):
                tones.append(q)
        tones = (tones[:4] or [bass + 12]) + [bass + 24] * 4
        tones = tones[:4]
        ev: list[_Ev] = []
        n8 = B * 2
        fast = e >= 0.82
        if tex != "ost":
            ev = self._texture(tex, c, bass, tones, start, B, center, v, second, e)
        for i in range(n8 if tex == "ost" else 0):
            k = cell[i % len(cell)]
            acc = 4 if i % 2 == 0 else 0
            vel = v - 6 + acc + round(12 * (e - CALM))
            if fast:
                ev.append(_Ev(start + i * 0.5, 0.25, tones[k], vel, "lh"))
                hi = tones[k] + 12
                ev.append(_Ev(start + i * 0.5 + 0.25, 0.25, hi if hi < center - 2 else tones[(k + 1) % 4], vel - 6, "lh"))
            else:
                ev.append(_Ev(start + i * 0.5, 0.5, tones[k], vel, "lh"))
        if tex != "ost":
            pass                                 # 低音は型の側で
        elif e >= 0.5:
            for beat in range(B):
                ev.append(_Ev(start + beat, 1, bass, v + 2 + (4 if beat == 0 else 0), "lh"))
        elif e >= 0.2 and not second:
            ev.append(_Ev(start, B, bass, v + 2, "lh"))
        if tex not in ("sparse",) and e >= 0.72 and bass - 12 >= 28 and (not second or e >= 0.85):
            ev.append(_Ev(start, B, bass - 12, v + 4, "lh"))
        if hit:
            # 山場の頭の一打：いちばん低いオクターブの低音と、和音をいっぱいに広げて
            if bass - 24 >= 21:
                ev.append(_Ev(start, B * 2, bass - 24, v + 14, "lh"))
            chord = [q for q in range(bass + 7, center + 1) if q % 12 in c.core_pcs][::2][:5]
            for k, q in enumerate(chord):
                ev.append(_Ev(start, B * 2, q, v + 10, "lh", roll=0.012 * k))
        return ev

    def _texture(self, tex: str, c: Chord, bass: int, tones: list[int], start: float, B: int, center: int,
                 v: int, second: bool, e: float) -> list[_Ev]:
        """場面の性格の伴奏の型（1 小節）。e が上がるほど音を足す。"""
        ev: list[_Ev] = []
        up = [q for q in range(bass + 7, center - 2) if q % 12 in c.core_pcs]      # 低音の 5 度上から旋律の下まで
        mid = [q for q in tones if q < center - 2] or tones
        dv = round(12 * (e - CALM))
        if tex == "sway":
            # 子守歌：1 拍目に低音、ほかの拍に和音を軽く（e が上がると 8 分の裏も）
            ev.append(_Ev(start, B, bass, v + 2, "lh"))
            for b in range(1, B):
                for q in mid[1:3]:
                    ev.append(_Ev(start + b, 0.9, q, v - 8 + dv, "lh"))
            if e >= 0.5:
                for b in range(B):
                    ev.append(_Ev(start + b + 0.5, 0.4, mid[0], v - 10 + dv, "lh"))
        elif tex == "chorale":
            # 祈り・重い場面：和音を置いて伸ばす。強いほど低音をオクターブで、和音を 2 回
            hits = [0] if e < 0.5 or B == 3 else [0, B // 2]
            for h in hits:
                ev.append(_Ev(start + h, B - h if h else (B // 2 if len(hits) > 1 else B), bass, v + 4, "lh"))
                for k, q in enumerate(mid[:3]):
                    ev.append(_Ev(start + h, B, q, v - 2 + dv, "lh", roll=0.01 * k))
        elif tex == "march":
            # 跳ねる刻み：強拍に低音、弱拍に短い和音（e が上がると裏拍も）
            for b in range(B):
                if b % 2 == 0:
                    ev.append(_Ev(start + b, 0.45, bass if b == 0 or e < 0.5 else bass + 7, v + 4 - (2 if b else 0), "lh"))
                else:
                    for q in mid[:2]:
                        ev.append(_Ev(start + b, 0.3, q, v - 6 + dv, "lh"))
                if e >= 0.6:
                    ev.append(_Ev(start + b + 0.5, 0.25, mid[-1], v - 10 + dv, "lh"))
            if B == 3:
                ev.append(_Ev(start + 2, 0.3, mid[0], v - 6 + dv, "lh"))
        elif tex == "pulse":
            # 不穏・戦い：低音を 8 分で連打（3+3+2 に強勢）。e ≥ 0.6 でオクターブ、e ≥ 0.82 で 16 分
            step = 0.25 if e >= 0.82 else 0.5
            n = int(B / step)
            accent = {0, 3, 6} if B == 4 else {0, 3}
            for i in range(n):
                k8 = int(i * step / 0.5)
                acc = 8 if (k8 in accent and (i * step) % 0.5 == 0) else 0
                q = bass if k8 % 4 != 3 else bass + 7
                ev.append(_Ev(start + i * step, step * 0.8, q, v - 4 + acc + dv, "lh"))
                if e >= 0.6 and bass - 12 >= 24:
                    ev.append(_Ev(start + i * step, step * 0.8, q - 12, v - 6 + acc + dv, "lh"))
            if e >= 0.45 and not second:
                for q in mid[1:3]:
                    ev.append(_Ev(start, B, q, v - 10 + dv, "lh"))
        elif tex == "sparse":
            # 孤独：低音を伸ばし、最後の拍に高い音をひとつ。e が上がると和音を 1 つ
            if not second or e >= 0.4:
                ev.append(_Ev(start, B, bass, v, "lh"))
            if up:
                ev.append(_Ev(start + B - 1, 1.5, up[-1], v - 10 + dv, "lh"))
            if e >= 0.45:
                for q in mid[1:3]:
                    ev.append(_Ev(start + 1, B - 1, q, v - 8 + dv, "lh"))
        elif tex == "flow":
            # 広いアルペジオ：低音から 2 オクターブを 8 分で上って戻る（e ≥ 0.82 で 16 分）
            arp = [bass] + up[::1][:6]
            if len(arp) < 3:
                arp = [bass, bass + 7, bass + 12]
            path = arp + arp[-2:0:-1]
            step = 0.25 if e >= 0.82 else 0.5
            for i in range(int(B / step)):
                ev.append(_Ev(start + i * step, step * 2, path[i % len(path)], v - 4 + (6 if i == 0 else 0) + dv, "lh"))
        return ev

    # ----------------------------------------------------------------- 伴奏
    def _pick_pattern(self, th: dict, B: int) -> str:
        # 細かいアルペジオ（16 分）は ripple の確率で。ほかは flow で選ぶ
        if self.rng.random() < th.get("ripple", 0.0):
            return "ripple"
        f = th["flow"]
        w = {"arp": f * 1.4, "pulse": f * 0.35, "sway": (1 - f) * (1.0 if B == 3 else 0.6),
             "block": (1 - f) * 0.7}
        r = self.rng.random() * sum(w.values())
        for k, v in w.items():
            r -= v
            if r <= 0:
                return k
        return "arp"

    def _bass_pitch(self, pc: int) -> int:
        cands = [q for q in range(36, 51) if q % 12 == pc]
        b = min(cands, key=lambda q: abs(q - self.prev_bass))
        self.prev_bass = b
        return b

    def _voicing(self, c: Chord, bass: int, ceiling: int, n: int = 4) -> list[int]:
        out: list[int] = []
        for q in range(bass + 3, ceiling):
            if q % 12 not in c.pcs:
                continue
            if q < 52 and q < bass + 7:      # 低い3度は濁るので避ける
                continue
            if out and q - out[-1] < 2:
                continue
            out.append(q)
            if len(out) >= n:
                break
        return out or [bass + 12]

    def _accomp_bar(self, c: Chord, start: float, B: int, pattern: str, center: int,
                    v: int, second: bool, rng: random.Random, e: float = CALM) -> list[_Ev]:
        bass = self._bass_pitch(c.bass) if not second else self.prev_bass
        ceiling = min(center - 4, 74 + round(4 * max(0.0, e - CALM)))
        vo = self._voicing(c, bass, ceiling, n=3 + round(3 * e))     # 静か 3 音 〜 頂点 6 音
        ev: list[_Ev] = []
        if e > 0.72 and bass - 12 >= 28 and not second:
            ev.append(_Ev(start, B, bass - 12, v + 2, "lh"))          # 盛り上がりでは低音をオクターブで
        if pattern == "ripple":
            # 16 分の細かいアルペジオ：低音を置いて、その上を和音の音で旋律のすぐ下まで上り下りする
            # （「忘れじの最果て」のような、中〜高音域がずっと細かく流れる伴奏）
            if not second:
                ev.append(_Ev(start, B, bass, v + 4, "lh"))
            top = min(center - 3, 79)
            tones = []
            for q in range(max(bass + 7, 50), top + 1):
                if q % 12 in c.pcs and (not tones or q - tones[-1] >= 3):
                    tones.append(q)
            tones = tones[-7:] or [bass + 12]
            path = list(range(len(tones))) + list(range(len(tones) - 2, 0, -1))
            off = len(path) // 2 if second else 0
            for i in range(B * 4):
                k = path[(i + off) % len(path)]
                acc = 3 if i % 4 == 0 else 0
                ev.append(_Ev(start + i * 0.25, 0.25, tones[k], v - 6 + acc, "lh"))
        elif pattern == "arp":
            tones = [bass] + vo
            up = list(range(len(tones)))
            path = up + up[-2:0:-1]
            if second:
                path = path[1:] + path[:1]
            for i in range(B * 2):
                k = path[i % len(path)]
                ev.append(_Ev(start + i * 0.5, 0.5, tones[k], v + (5 if k == 0 else 0) - (i % 2) * 3, "lh"))
        elif pattern == "sway":
            if not second or rng.random() < 0.6:
                ev.append(_Ev(start, B, bass, v + 4, "lh"))
            for q in vo[:3]:
                ev.append(_Ev(start + 1, B - 1, q, v - 4, "lh"))
            if B == 4:
                for q in vo[:3]:
                    ev.append(_Ev(start + 3, 1, q, v - 9, "lh"))
        elif pattern == "pulse":
            ev.append(_Ev(start, B, bass, v + 2, "lh"))
            for beat in range(B):
                for q in vo[:3]:
                    ev.append(_Ev(start + beat, 1, q, v - 8 + (2 if beat == 0 else 0), "lh"))
        else:  # block
            if not second or rng.random() < 0.4:
                tones = [bass] + vo
                for i, q in enumerate(tones):
                    ev.append(_Ev(start, B, q, v + (4 if i == 0 else -2) - (6 if second else 0), "lh",
                                  roll=0.03 * i))
        return ev

    # ----------------------------------------------------------------- 旋律
    def _habit_bar(self, B: int, cells: dict, rng: random.Random) -> list[tuple]:
        """渡した曲のリズムの癖で 1 小節：拍ごとに、その曲で 1 拍の中の鳴り始めの並び（"x.x." など）を
        その割合で選ぶ。音は次の鳴り始めまで伸ばす（"...." の拍は前の音を伸ばす。小節の頭なら休み）。"""
        names, w = list(cells), list(cells.values())
        onsets = []
        for beat in range(B):
            cell = rng.choices(names, w)[0]
            onsets += [beat + k / 4 for k, ch in enumerate(cell) if ch == "x"]
        return [(a, (onsets[i + 1] if i + 1 < len(onsets) else B) - a) for i, a in enumerate(onsets)]

    def _rhythm_bar(self, B: int, d: float, s: float, rng: random.Random, cadence: bool,
                    habits: dict | None = None) -> list[tuple]:
        """(拍, 長さ) のリスト。None の音高は休符扱いしない（休符は入れない）。"""
        if habits and not cadence:
            return self._habit_bar(B, habits["cells"], rng)
        if cadence:
            ev = []
            start = 0.0
            if rng.random() < 0.4 and B >= 3:
                ev.append((0.0, 1.0))
                start = 1.0
            length = B - start - (1.0 if (B - start) > 2 and rng.random() < s else 0.0)
            ev.append((start, length))
            return ev
        ev, pos = [], 0.0
        while pos < B - 1e-9:
            rem = B - pos
            opts: list[tuple[float, list, float]] = [
                (1, [(0, 1)], 1.0),
                (1, [(0, .5), (.5, .5)], d * 1.6),
                (1, [], s * s * (3.0 if pos > 0 else 1.0)),
                (1, [(0, .25), (.25, .25), (.5, .5)], d * d * 0.5),
            ]
            if rem >= 2:
                opts += [(2, [(0, 2)], (1 - d) * 1.5), (2, [(0, 1.5), (1.5, .5)], 0.7)]
            if rem >= 3:
                opts.append((3, [(0, 3)], (1 - d) * 0.7))
            r = rng.random() * sum(o[2] for o in opts)
            for length, cell, w in opts:
                r -= w
                if r <= 0:
                    break
            ev += [(pos + a, b) for a, b in cell]
            pos += length
        return ev

    def _melody(self, p: _Piece, part: str, chords: list[Chord], B: int, center: int, st: Style,
                th: dict, tonic: int, minor: bool, cadence: bool, rng: random.Random,
                ebar: list[float] | None = None) -> list[_Ev]:
        bars = len(chords)
        base = part.rstrip("'")
        ebar = ebar or [CALM] * bars
        emid = sum(ebar) / len(ebar)
        # 盛り上がるほど細かく、休みを少なく
        d = min(1.0, max(0.0, th["density"] + 0.45 * (emid - CALM)))
        s = min(1.0, max(0.0, th["space"] - 0.6 * (emid - CALM)))
        # 旋律は小節ごとに「その和音に合わせた音階」で歩く。曲の調の音階のままだと、調の外の和音
        # （G♭maj9、♯11 など）の上で半音ぶつかり、わざと外したように聞こえた（調の外の和音の上で、
        # 旋律の長さの 24〜34% が伴奏と半音で濁っていた）
        key_penta = set(scale_pcs(tonic, minor, penta=True))
        bar_pcs = [chord_scale_pcs(tonic, minor, c) for c in chords]
        bar_scale = [[q for q in range(36, 101) if q % 12 in pcs] for pcs in bar_pcs]
        bar_penta = [(key_penta & pcs) or pcs for pcs in bar_pcs]
        lo, hi = center - 10, min(86, center + 10)

        # 動機（2 小節）。同じ曲の同じ部分では使い回す
        if base in p.motifs:
            rhythm, contour = p.motifs[base]
        else:
            # 動機は 1 小節目に 2 音以上、2 小節で 4 音以上（1 音だけの小節では形にならない）
            for _ in range(8):
                rhythm = [(a, b) for a, b in self._rhythm_bar(B, d, s * 0.6, rng, False, p.habits)]
                rhythm += [(a + B, b) for a, b in self._rhythm_bar(B, d, s, rng, False, p.habits)]
                if sum(a < B for a, _ in rhythm) >= 2 and len(rhythm) >= 4:
                    break
            contour = None
            if part != "outro":
                p.motifs[base] = (rhythm, None)

        # 4 小節のフレーズ = 動機（2 小節）→ 展開（動機の 1 小節目を、高さをずらしてもう一度 = ゼクエンツ）→ 終止。
        # 8 小節なら 前半は半終止、後半は終止（問いと答え）。旋律の材料はすべて動機から作る。
        # （前は 3 小節目をその場の乱数で作っていて、長い音 1 つで止まったり、動機と関係ない音になったりして、
        # 旋律がつながって聞こえなかった）
        plan: list[tuple[str, float]] = []
        if part == "outro":
            plan = [("free", 0), ("cad", 1), ("hold", 2)]
        elif p.build and bars % 8 == 0:
            # 組み立てる曲：2 小節の動機を 3 回くり返し、4 回目だけ変えて（高さをずらした展開 → 終止）締める
            # （アサヒ音楽教室「1 曲を作る 7 ステップ」の「3 回くり返して 4 回目だけ少し変える」。
            # 1 回目の 2 小節が問い、くり返しのあとの展開と終止が答え）
            for _ in range(bars // 8):
                plan += [("motif", 0), ("motif", 1)] * 3 + [("dev", 2), ("end", 3)]
        else:
            for ph in range(bars // 4):
                plan += [("motif", 0), ("motif", 1), ("dev", 2), ("cad" if ph % 2 == 0 else "end", 3)]

        notes: list[tuple[float, float, str]] = []   # (拍, 長さ, 種類)
        for bar, (kind, _) in enumerate(plan):
            o = bar * B
            if kind == "motif":
                half = 0 if (bar % 2) == 0 else B
                notes += [(o + a - half, b, "motif") for a, b in rhythm if half <= a < half + B]
            elif kind == "dev":
                notes += [(o + a, b, "dev") for a, b in rhythm if a < B]
            elif kind == "free":
                notes += [(o + a, b, "free") for a, b in self._rhythm_bar(B, d, s, rng, False, p.habits)]
            elif kind in ("cad", "end"):
                notes += [(o + a, b, kind) for a, b in self._rhythm_bar(B, d, s, rng, True)]
            else:  # hold
                notes.append((o, B * 1.5, "end"))

        prev = max(lo, min(hi, self.prev_mel))
        last_iv = self.prev_iv              # 前のセクションの最後の動きを引き継ぐ（境目でも決まりを効かせる）
        since_leap = self.since_leap
        stored = contour          # 前のセクションで決めた動機の音程（なければ今回決める）
        recorded: list[int] = []
        occ_j = [0, 0, 0, 0]
        head = prev               # そのフレーズで動機を始めた音（展開はここからずらす）
        max_leap = 5 + round(4 * th["leapiness"])     # 跳躍の上限（半音）。跳躍の好み 0 で 5、1 で 9
        turn = 3 + round(3 * th["leapiness"])         # これ以上動いたら次は一歩戻る（初期値で 4 半音）
        dev_bar, dev_j = -1, 0
        out: list[_Ev] = []
        for t, dur, kind in notes:
            occ = -1
            bar = min(int(t // B), bars - 1)
            c = chords[bar]
            scale, penta = bar_scale[bar], bar_penta[bar]
            strong = (t % B) == 0 or (B == 4 and (t % B) == 2) or dur >= 1.5
            x = (t % (4 * B)) / (4 * B)
            target = center - 3 + 7 * math.sin(math.pi * x)

            steps_src = None
            if kind == "dev":
                if bar != dev_bar:
                    dev_bar, dev_j = bar, 0
                j = dev_j
                dev_j += 1
                steps_src = stored or recorded
                if j >= len(steps_src):
                    steps_src = None
            if kind == "motif":
                occ = min(3, (bar % 8) // 2) if p.build else (0 if (bar % 8) < 4 else 1)
                j = occ_j[occ]
                occ_j[occ] += 1
                steps_src = stored if occ == 0 else (stored or recorded)
                if steps_src is not None and j >= len(steps_src):
                    steps_src = None

            if kind == "end":
                # フレーズの終わりは主和音の音で落ち着く。ただし今の和音にもある音だけ（前は和音を見ずに選んで、
                # D の和音の上で G を伸ばす、のように長い音が濁っていた）
                home = {tonic} if rng.random() < 0.6 else {(tonic + (3 if minor else 4)) % 12, (tonic + 7) % 12}
                pcs = (home & c.core_pcs) or ({tonic, (tonic + (3 if minor else 4)) % 12, (tonic + 7) % 12} & c.core_pcs) \
                    or c.core_pcs
                pitch = nearest_with_pc(int(prev), pcs, lo, hi)
            elif kind == "cad":
                pcs = c.core_pcs - {c.root} or c.core_pcs
                pitch = nearest_with_pc(int(prev), pcs, lo, hi)
            elif kind == "dev" and j == 0:
                # ゼクエンツの頭：前半のフレーズは上へ（盛り上げる）、後半は下へ（落ち着く方へ）
                seq = rng.choice([1, 1, 2]) * (1 if (bar % 8) < 4 else -1)
                pitch = _step(scale, head, seq)
                if _clash(pitch, c) or _avoid(pitch, c):
                    pitch = nearest_with_pc(pitch, c.core_pcs, lo, hi)
            elif steps_src is not None and j > 0:
                # 動機の繰り返し: 音階上の音程を保って、今の和音へ移す
                pitch = _step(scale, prev, steps_src[j])
                if (strong or dur >= 1) and _avoid(pitch, c):
                    pitch = nearest_with_pc(pitch, c.core_pcs, lo, hi)
            elif strong or (steps_src is not None and j == 0):
                pool = c.core_pcs if rng.random() < 0.7 else c.pcs
                cands = [q for q in range(lo, hi + 1) if q % 12 in pool]
                # 強拍は、前の音にいちばん近い和音の音へ歩いて着く。目標の高さは上がるか下がるかを決める程度
                # （和音の音どうしは 3〜5 半音離れているので、近さを強く見ないと跳び跳びになる）
                w_step = 2.4 - 1.2 * th["leapiness"]
                # 同じ音にとどまるより 1 歩動く。渡した曲で同じ音が続くなら、その割合でとどまってよい
                stay = 2.4 * w_step if not (p.habits and rng.random() < p.habits["steps"][0]) else -9.0
                pitch = min(cands, key=lambda q: abs(q - prev) * w_step + abs(q - target) * 0.15
                            + (stay if q == prev else 0.0) + rng.random() * 1.0
                            + (th["pentatonic"] * 6.0 if q % 12 not in penta else 0.0)
                            + (2.0 if _clash(q, c) else 0.0))
            else:
                direction = 1 if target > prev else -1
                if abs(last_iv) >= 5:
                    direction = -1 if last_iv > 0 else 1        # 跳躍のあとは反対へ
                elif rng.random() < 0.3:
                    direction = -direction
                r = rng.random()
                lp = th["leapiness"]
                steps = 1 if r > lp * 0.6 else (2 if r > lp * 0.25 else rng.randint(3, 5))
                if p.habits:
                    # 渡した曲の音の動き（音階で何歩）の割合で。同じ音にとどまる割合もその曲に合わせる
                    hs = p.habits["steps"]
                    steps = rng.choices(range(len(hs)), hs)[0]
                    steps = min(steps, 4)
                if not (lo <= _step(scale, prev, direction * steps) <= hi):
                    direction = -direction
                pitch = _step(scale, prev, direction * steps) if steps else prev
                if steps and pitch % 12 not in penta and rng.random() < th["pentatonic"]:
                    pitch = _step(scale, pitch, direction)
                if dur >= 1 and _avoid(pitch, c):
                    pitch = nearest_with_pc(pitch, c.core_pcs, lo, hi)
            if pitch % 12 not in penta and kind != "end" and rng.random() < th["pentatonic"]:
                alt = [q for q in range(pitch - 2, pitch + 3) if q % 12 in penta and not _clash(q, c)]
                if alt:
                    pitch = min(alt, key=lambda q: abs(q - pitch))
            pitch = max(lo, min(hi, pitch))
            if pitch % 12 not in bar_pcs[bar]:          # 端で丸めたり五音へ寄せたりして外れた音を戻す
                pitch = nearest_with_pc(pitch, bar_pcs[bar], lo, hi)
            # 強拍と長い音は、和音と半音でぶつからない音に。渡した曲の癖で弾くときは短い音も（細かい音が増えて、
            # 伴奏と半音で隣り合う割合が 0.8% → 1.7% に増えたため）
            if (strong or dur >= 1 or p.habits) and _clash(pitch, c):
                pitch = nearest_with_pc(pitch, c.core_pcs, lo, hi)
            # 動きを整える。歌える旋律は、ほとんど隣の音へ順次進行で動き、跳んだら反対へ一歩戻る。
            # - 跳躍の上限（max_leap）を超える動きと増 4 度は、同じ向きで上限以内の音にする
            # - turn 半音以上動いたら、次は反対へ順次進行（2 半音以内）で戻る（大きく動くのを続けない）
            # （前は「5 半音以上跳んだら 4 半音以内で戻す」で、4〜5 半音の往復＝ジグザグになっていた）
            if True:
                ok_pcs = c.core_pcs if (strong or dur >= 1) else bar_pcs[bar]
                iv = pitch - prev
                if abs(iv) >= turn and since_leap < 2 and abs(last_iv) < turn:
                    # 跳んでから 2 音たつまでは跳ばない：同じ向きに順次進行で
                    way = 1 if iv > 0 else -1
                    near = [prev + way, prev + way * 2]
                    cands = [q for q in near if q % 12 in bar_pcs[bar] and not _clash(q, c)]
                    if cands:
                        pitch = cands[0]
                elif abs(last_iv) >= turn and not (iv * last_iv < 0 and abs(iv) <= 2):
                    back = -1 if last_iv > 0 else 1
                    near = [prev + back, prev + back * 2]
                    cands = [q for q in near if q % 12 in bar_pcs[bar] and not _clash(q, c)] or \
                            [q for q in near + [prev + back * 3] if q % 12 in ok_pcs]
                    if cands:
                        pitch = cands[0]
                elif abs(iv) > max_leap or abs(iv) == 6:
                    way = 1 if iv > 0 else -1
                    cands = [q for q in range(prev, prev + way * (max_leap + 1), way)
                             if q != prev and abs(q - prev) != 6 and q % 12 in ok_pcs and lo - 2 <= q <= hi + 2]
                    if cands:
                        pitch = min(cands, key=lambda q: abs(q - pitch))
            if kind == "motif" and occ == 0 and stored is None:
                recorded.append(0 if not recorded else _scale_dist(scale, prev, pitch))
            if kind == "motif" and j == 0:
                head = pitch
            last_iv = pitch - prev
            since_leap = 0 if abs(last_iv) >= turn else since_leap + 1
            prev = pitch

            vel = st.base_velocity + 8 + 6 * math.sin(math.pi * x) + (3 if strong else 0) + rng.gauss(0, 3)
            out.append(_Ev(t, dur, pitch, vel, "mel"))
            # 頂点では旋律をオクターブで重ねる（拍頭と長い音）
            if ebar[bar] > 0.78 and (strong or dur >= 1) and pitch - 12 >= center - 14:
                out.append(_Ev(t, dur, pitch - 12, vel - 10, "rh"))
                if p.build and ebar[bar] > 0.9:
                    # 山場では、旋律とそのオクターブ下のあいだを和音の音で埋める（右手の和音で旋律を鳴らす）
                    fill = [q for q in range(pitch - 9, pitch - 2) if q % 12 in c.core_pcs][-2:]
                    out += [_Ev(t, dur, q, vel - 14, "rh") for q in fill]
            # 長い音の下に和声音を添える
            if dur >= 2 and rng.random() < th["color"] * 0.35:
                below = [q for q in range(pitch - 9, pitch - 2) if q % 12 in c.pcs]
                if below:
                    out.append(_Ev(t, dur, rng.choice(below), vel - 14, "rh"))
        if base in p.motifs and p.motifs[base][1] is None and recorded:
            p.motifs[base] = (rhythm, recorded)
        self.prev_mel = prev
        self.prev_iv, self.since_leap = last_iv, since_leap
        return out


PART_OF = {"intro": "intro", "theme": "A", "rise": "B", "climax": "S", "break": "A'", "fall": "A'", "end": "A'"}


def story_plan(story: dict, meter: int, bpm: float) -> tuple[list, list, list]:
    """物語の場面を、セクションの並び（part, e0, e1）・小節数・場面に直す。最後に 3 小節の後奏を足す。
    小節数は場面の長さの重み（len）で、合わせて約 BUILD_SECONDS 秒になるように 4 小節単位で割り振る（1 場面 4〜16 小節）。"""
    scenes = story["scenes"]
    bar_s = meter * 60.0 / bpm
    units = max(len(scenes), round((BUILD_SECONDS - 4 * bar_s) / (4 * bar_s)))
    w = sum(s["len"] for s in scenes)
    bars = [4 * max(1, min(4, round(s["len"] / w * units))) for s in scenes]
    plan, prev = [], ""
    for s in scenes:
        part = PART_OF[s["kind"]]
        if part == "S" and prev in ("S", "S'"):
            part = "S'"
        plan.append((part, s["e0"], s["e1"]))
        prev = part
    plan.append(("outro", min(0.2, scenes[-1]["e1"] + 0.05), 0.03))
    return plan, bars + [3], list(scenes) + [None]


def build_plan(meter: int, bpm: float) -> list[tuple[str, float, float]]:
    """約 BUILD_SECONDS 秒の「組み立てる」曲の並び。1 セクション = 8 小節なので、テンポから数を決める。
    最初の山 → 消える → 大きく組み直して頂点 → 引いて終わる（参考の録音の音量の推移に合わせた割合）。"""
    sec = 8 * meter * 60.0 / bpm
    n = max(8, min(20, round(BUILD_SECONDS / sec)))
    body = n - 5                                   # 前奏・休み・最後の山・引き・後奏 を除いた、組み上げるセクション
    k1 = max(2, round(body * 0.5))
    k2 = max(2, body - k1)
    plan = [("intro", .12, .2)]
    for i in range(k1):                             # 最初の山へ（主題 A。最後は S で山）
        a, b = .15 + .65 * i / k1, .15 + .65 * (i + 1) / k1
        plan.append(("S" if i == k1 - 1 else "A", a, b))
    plan.append(("A'", .18, .3))                    # ほとんど消える（主題を静かに）
    for i in range(k2):                             # もっと大きく組み直す
        a, b = .35 + .6 * i / k2, .35 + .6 * (i + 1) / k2
        plan.append(("S" if i == k2 - 1 else "B", a, b))
    plan.append(("S'", .95, 1.0))                   # 頂点をもう一度
    plan.append(("A'", .6, .22))                    # 引いていく
    plan.append(("outro", .4, .03))
    return plan


def _step(scale: list[int], pitch: int, steps: int) -> int:
    idx = min(range(len(scale)), key=lambda i: abs(scale[i] - pitch))
    return scale[max(0, min(len(scale) - 1, idx + steps))]


def _scale_dist(scale: list[int], a: int, b: int) -> int:
    ia = min(range(len(scale)), key=lambda i: abs(scale[i] - a))
    ib = min(range(len(scale)), key=lambda i: abs(scale[i] - b))
    return ib - ia


def _avoid(pitch: int, c: Chord) -> bool:
    """和音の構成音の半音上（例: 長3度の上の4度）は、長く伸ばすと濁る。"""
    pc = pitch % 12
    return pc not in c.pcs and any((pc - x) % 12 == 1 for x in c.core_pcs)


def _clash(pitch: int, c: Chord) -> bool:
    """和音の構成音と半音でぶつかる（長7度の響きを含む）。"""
    pc = pitch % 12
    return pc not in c.pcs and any((pc - x) % 12 in (1, 11) for x in c.pcs)


def _fix_overlaps(notes: list[Note]) -> list[Note]:
    """同じ高さの音が重なると次の打鍵が切れるので、前の音を短くする。"""
    by_pitch: dict[int, list[Note]] = {}
    for n in sorted(notes, key=lambda n: n.t):
        by_pitch.setdefault(n.pitch, []).append(n)
    out = []
    for lst in by_pitch.values():
        keep: list[Note] = []
        for n in lst:
            if keep and n.t - keep[-1].t < 0.03:
                keep[-1].vel = max(keep[-1].vel, n.vel)
                keep[-1].dur = max(keep[-1].dur, n.dur)
                continue
            if keep and keep[-1].t + keep[-1].dur > n.t - 0.01:
                keep[-1].dur = max(0.03, n.t - 0.01 - keep[-1].t)
            keep.append(n)
        out += keep
    return sorted(out, key=lambda n: n.t)
