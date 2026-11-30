"""曲の物語：組み立てる曲（composer form="build"）の 1 曲ごとに、短い物語を作り、その場面の並びで曲を組む。

1 場面 = 1 セクション。場面ごとに
  text   … 場面の一文（画面に出す）
  kind   … intro / theme / rise / climax / break / fall / end（どのセクションとして作るか）
  e0, e1 … 盛り上がり 0..1（始め → 終わり）
  mood   … hope / sad / tense / calm（4 和音の回し方を選ぶ。composer.ROTATIONS）
  len    … 長さの重み 1..3（曲が約 5 分になるように、4 小節単位で割り振る）

物語はローカル LLM（Ollama）に作らせる。モデルは PIANO_STORY_LLM（なければ PIANO_LLM、なければ qwen3.5:9b）。
PIANO_STORY_LLM=off、または Ollama に届かない・答えが壊れているときは、手持ちの場面の型から作る（make_local）。
LLM は数秒〜数十秒かかるので、いまの曲を弾いている間に次の曲の分を作っておく（StoryMaker）。
"""
from __future__ import annotations

import json
import os
import random
import threading
import urllib.request

KINDS = ("intro", "theme", "rise", "climax", "break", "fall", "end")
MOODS = ("hope", "sad", "tense", "calm")
# 場面の性格（composer.CHARACTERS）：和声・長短・伴奏の型・テンポ・音域を変える。LLM にはこの説明で選ばせる
CHARS = {
    "peaceful": "のどか・穏やかな日常（長調、子守歌の伴奏、少しゆっくり）",
    "warm": "温かい・やさしい（長調、なめらかなアルペジオ）",
    "playful": "コミカル・おどけた・にぎやか（長調、跳ねる刻み、速め、短く切る旋律）",
    "lonely": "孤独・虚しさ・ひとりきり（短調、音が少ない、ゆっくり揺れる）",
    "despair": "絶望・死・重さ（短調、重い和音を置く、遅い、低い）",
    "ominous": "不穏・恐れ・何かが迫る（短調、低音の連打、半音でぶつかる和音、低い）",
    "battle": "戦い・追われる・激しい（短調、低音の速い連打、速い）",
    "grief": "悲しみ・懺悔・涙（短調、音が少ない、遅い）",
    "resolve": "決意・立ち上がる・前へ進む（長調、行進のような刻み、♭VI–♭VII–I）",
    "farewell": "別れ・切ない思い出・余韻（長調、IV–V–iii–vi、広いアルペジオ、ゆっくり）",
    "prayer": "祈り・厳かさ・感謝（長調、コラールのように和音を置く、ゆっくり）",
}
MIN_SCENES, MAX_SCENES = 8, 14


def _model() -> str | None:
    m = os.environ.get("PIANO_STORY_LLM") or os.environ.get("PIANO_LLM") or "qwen3.5:9b"
    return None if m.lower() in ("off", "0", "none", "") else m


PROMPT = """5 分ほどのピアノ曲のための、短い物語を作ってください。曲はこの物語の場面の順に進み、場面の盛り上がりがそのまま音の大きさ・厚さになります。
{tone}
{theme}

JSON だけで答えてください：
{{"title": "物語の題（12 字以内）", "tone": "major|minor",
  "scenes": [{{"text": "場面の一文（30 字以内）", "kind": "intro|theme|rise|climax|break|fall|end",
              "energy": [始め, 終わり], "char": "{chars}", "len": 1|2|3}}, ...]}}

決まり：
- 場面は 9〜13。最初は intro（energy 0.1〜0.2 の静かな始まり）、最後は end（0.1 以下へ消えていく）
- 物語の山場（climax）を 1〜2 回。いちばん大きな山場は energy 1.0。山場の前は rise で少しずつ上げる
- 山場のあいだに、一度静かになる場面（break、energy 0.2 前後）を入れると山がはっきりする
- energy は 0〜1
- char は場面の性格。場面の中身にいちばん合うものを選ぶ（同じものばかりにせず、物語の移り変わりで変える）：
{char_list}
- len は場面の長さの重み（1＝短い、3＝長い）"""

# LLM が使えないときの場面の型：(kind, e0, e1, mood, len, 文の候補)
_ARCS: list[list[tuple]] = [
    [("intro", .12, .2, "calm", 2, ["夜明け前、港はまだ眠っている", "誰もいない駅に、始発を待つ灯りがひとつ"]),
     ("theme", .2, .35, "calm", 2, ["少女は古い地図を広げる", "旅人は鞄ひとつで歩き出す"]),
     ("theme", .35, .5, "hope", 2, ["遠くの山並みが、少しずつ色を取り戻す", "知らない町の名前を、声に出してみる"]),
     ("rise", .5, .75, "tense", 2, ["雲が低くなり、風が向きを変える", "道が途切れ、引き返すか迷う"]),
     ("climax", .8, .95, "hope", 2, ["嵐を抜けて、目の前に海が開ける", "峠を越えると、町の灯りが一面に広がる"]),
     ("break", .2, .25, "sad", 2, ["けれど、隣にいたはずの人はもういない", "振り返ると、来た道は霧の中に消えている"]),
     ("rise", .35, .6, "sad", 1, ["残された手紙を、もう一度読む", "それでも、約束の場所へ向かう"]),
     ("rise", .6, .85, "tense", 2, ["鐘が鳴り、人々が広場へ集まってくる", "足は速くなり、心臓の音が大きくなる"]),
     ("climax", .95, 1.0, "hope", 2, ["空いっぱいに星が降る", "朝日が昇り、すべてが金色に染まる"]),
     ("climax", 1.0, .9, "hope", 1, ["名前を呼ぶ声が、遠くから届く", "ふたりは同じ空を見上げる"]),
     ("fall", .55, .25, "calm", 2, ["灯りがひとつずつ消えていく", "波の音だけが残る"]),
     ("end", .2, .03, "calm", 1, ["そして、また夜が来る", "物語は、静かに閉じられる"])],
    [("intro", .12, .18, "sad", 2, ["雨の匂いがする、古いアパートの窓辺", "冬の公園、ベンチに積もった雪"]),
     ("theme", .2, .35, "sad", 2, ["ピアノの上に、色あせた写真が一枚", "使われなくなった傘が、玄関に立てかけてある"]),
     ("theme", .35, .5, "calm", 2, ["写真の中で、ふたりは笑っている", "あの日の帰り道を、ゆっくり思い出す"]),
     ("rise", .5, .8, "tense", 2, ["電話が鳴る。知らない番号から", "封筒の消印は、遠い町の名前"]),
     ("climax", .85, .95, "sad", 2, ["走って、走って、駅の階段を駆け上がる", "閉まりかけた扉に、手を伸ばす"]),
     ("break", .18, .25, "sad", 2, ["ホームには、もう誰もいない", "声は届かず、列車は行ってしまう"]),
     ("rise", .35, .65, "hope", 2, ["それでも、次の列車の時刻を確かめる", "雨が上がり、雲の切れ間から光が差す"]),
     ("rise", .65, .85, "hope", 1, ["窓の外に、見覚えのある海が見えてくる", "改札の向こうに、手を振る影"]),
     ("climax", .95, 1.0, "hope", 3, ["ようやく、ただいまと言える", "抱きしめた肩が、あの日と同じ温かさ"]),
     ("fall", .6, .25, "calm", 2, ["ふたりで歩く帰り道に、街灯がともる", "窓辺の写真に、新しい一枚が加わる"]),
     ("end", .2, .03, "calm", 1, ["雨音はもう聞こえない", "部屋に、やさしい静けさが戻る"])],
]
_TITLES = [["星の降る町", "夜明けの港", "風の行方", "地図のない旅"], ["遠い約束", "冬の手紙", "あの日の駅", "雨の窓辺"]]


def make_local(rng: random.Random, minor: bool) -> dict:
    ai = rng.randrange(len(_ARCS))
    arc = _ARCS[ai]
    scenes = [{"text": rng.choice(texts), "kind": k, "e0": a, "e1": b,
               "mood": ("sad" if minor and m == "hope" and rng.random() < 0.3 else m), "len": ln}
              for k, a, b, m, ln, texts in arc]
    stretch(scenes)
    return {"title": rng.choice(_TITLES[ai]), "scenes": scenes, "by": "型"}


def make_llm(model: str, minor: bool | None, timeout: float = 120.0, theme: str | None = None) -> dict:
    """minor が None なら、調の長短も物語に合わせて LLM に選ばせる（お題を渡したとき）。"""
    if minor is None:
        tone = "曲の調（長調 major / 短調 minor）は、物語に合うほうを選んで tone に書いてください。"
    else:
        tone = f"曲の調は{'短調（切ない・暗め）' if minor else '長調（明るい・あたたかい）'}なので、物語の空気もそれに合わせてください（tone は {'minor' if minor else 'major'}）。"
    th = (f"題材は「{theme}」です。この題材の物語にしてください（場面の起伏がはっきりするように）。" if theme
          else "題材は自由です（人・風景・旅・季節・街・別れ・再会など。毎回ちがうものに）。")
    prompt = PROMPT.format(tone=tone, theme=th, chars="|".join(CHARS),
                           char_list="\n".join(f"  {k}＝{v}" for k, v in CHARS.items()))
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "format": "json", "stream": False, "think": False,
                       "options": {"temperature": 0.9}}).encode()
    req = urllib.request.Request(os.environ.get("OLLAMA_HOST", "http://localhost:11434") + "/api/chat",
                                 data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        content = json.loads(r.read())["message"]["content"]
    d = json.loads(content)
    st = validate(d)
    st["by"] = model
    if minor is None and d.get("tone") in ("major", "minor"):
        st["minor"] = d["tone"] == "minor"          # 作曲側は、これがあれば曲の長短をこれに合わせる
    if theme:
        st["theme"] = theme
    return st


def validate(d: dict, max_scenes: int = MAX_SCENES) -> dict:
    """LLM の答えを、曲に使える形に直す（直せないほど壊れていれば ValueError）。"""
    raw = d.get("scenes") or []
    scenes = []
    for s in raw[:max_scenes]:
        if not isinstance(s, dict):
            continue
        en = s.get("energy") or [0.4, 0.4]
        if not isinstance(en, (list, tuple)) or len(en) < 2:
            en = [float(en), float(en)] if isinstance(en, (int, float)) else [0.4, 0.4]
        e0, e1 = (max(0.0, min(1.0, float(x))) for x in en[:2])
        kind = s.get("kind") if s.get("kind") in KINDS else "theme"
        mood = s.get("mood") if s.get("mood") in MOODS else "calm"
        char = s.get("char") if s.get("char") in CHARS else None
        try:
            ln = max(1, min(3, int(s.get("len", 2))))
        except (TypeError, ValueError):
            ln = 2
        text = str(s.get("text", "")).strip()[:40]
        scenes.append({"text": text, "kind": kind, "e0": e0, "e1": e1, "mood": mood, "len": ln,
                       **({"char": char} if char else {})})
    if len(scenes) < MIN_SCENES - 2:
        raise ValueError(f"場面が少なすぎる（{len(scenes)}）")
    # 始めは静かに、終わりは消える。山場がなければ、いちばん高い場面を山場にして 1.0 まで上げる
    scenes[0].update(kind="intro", e0=min(scenes[0]["e0"], 0.2), e1=min(scenes[0]["e1"], 0.3))
    scenes[-1].update(kind="end", e1=min(scenes[-1]["e1"], 0.08))
    top = max(range(1, len(scenes) - 1), key=lambda i: max(scenes[i]["e0"], scenes[i]["e1"]))
    if max(scenes[top]["e0"], scenes[top]["e1"]) < 0.95:
        scenes[top].update(kind="climax", e1=1.0, e0=max(scenes[top]["e0"], 0.85))
    for s in scenes[1:-1]:
        if s["kind"] in ("intro", "end"):
            s["kind"] = "theme"
    stretch(scenes)
    out = {"title": str(d.get("title", "")).strip()[:30] or "無題", "scenes": scenes}
    if d.get("tone") in ("major", "minor"):
        out["minor"] = d["tone"] == "minor"
    return out


def load(path: str) -> dict:
    """手で書いた物語（JSON。make_llm に返させる形と同じ）を読む。小説の章などから曲を作るとき（piano render --story）。"""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    st = validate(d, max_scenes=24)       # 章のように長い物語は、場面を多めに許す
    st["by"] = "file"
    return st


def stretch(scenes: list[dict]) -> None:
    """盛り上がりの差を、0.05〜1.0 いっぱいに広げる（LLM は控えめな数を付けがちで、山が山に聞こえなかった）。
    休み（break）は 0.28 以下、山場（climax）は 0.88 以上にする。"""
    xs = [x for s in scenes for x in (s["e0"], s["e1"])]
    lo, hi = min(xs), max(xs)
    span = max(1e-6, hi - lo)
    for s in scenes:
        for k in ("e0", "e1"):
            v = 0.05 + 0.95 * (s[k] - lo) / span
            if s["kind"] == "break":
                v = min(v, 0.28)
            elif s["kind"] == "climax":
                v = max(v, 0.88)
            s[k] = round(v, 3)


class StoryMaker:
    """次の曲の物語を、いまの曲を弾いている間に作っておく。take は待たない（間に合わなければ手持ちの型から）。"""

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.model = _model()
        self.ready: dict | None = None
        self.minor: bool | None = None
        self.last_error = ""
        self.themed: dict | None = None
        self._busy = threading.Lock()

    def request(self, minor: bool) -> None:
        if self.model is None or not self._busy.acquire(blocking=False):
            return
        self.minor, self.ready = minor, None

        def run():
            try:
                self.ready = make_llm(self.model, minor)
                self.last_error = ""
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"[:200]
            finally:
                self._busy.release()
        threading.Thread(target=run, daemon=True).start()

    def take(self, minor: bool) -> dict:
        if self.themed is not None:                 # お題の物語は、長短に関係なく先に使う
            st, self.themed = self.themed, None
            return st
        st, self.ready = self.ready, None
        if st is not None and self.minor == minor:
            return st
        return make_local(self.rng, minor)

    def set_theme(self, theme: str, on_ready=None, on_fail=None) -> None:
        """お題で物語を作る（長短も物語に合わせる）。できたら on_ready(物語) を呼ぶ。次の曲はこの物語で弾く。"""
        def run():
            with self._busy:                        # 次の曲の分を作っている最中なら、終わってから
                try:
                    if self.model is None:
                        raise RuntimeError("物語の LLM が無効です（PIANO_STORY_LLM=off）")
                    st = make_llm(self.model, None, theme=theme)
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{type(e).__name__}: {e}"[:200]
                    if on_fail:
                        on_fail(self.last_error)
                    return
            self.themed = st
            if on_ready:
                on_ready(st)
        threading.Thread(target=run, daemon=True).start()


class SyncStories:
    """書き出し（piano render）用：物語ができるまで待つ。LLM が使えなければ手持ちの型から。"""

    def __init__(self, seed: int | None = None, theme: str | None = None, story: dict | None = None):
        self.rng = random.Random(seed)
        self.model = _model()
        self.last: dict | None = None
        self.theme = theme
        self.story = story          # 最初の曲はこの物語で（--story）

    def request(self, minor: bool) -> None:
        pass

    def take(self, minor: bool) -> dict:
        st, self.story = self.story, None
        if st is None and self.model:
            try:
                st = make_llm(self.model, None if self.theme else minor, theme=self.theme)
                self.theme = None
            except Exception:  # noqa: BLE001
                st = None
        self.last = st or make_local(self.rng, minor)
        return self.last
