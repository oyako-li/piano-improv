"""シミュの 88 鍵の寸法。実物の鍵盤の機種が分かったら、ここの値を写す（docs/design/body.md の B-01）。

座標：x = 低音 → 高音、y = 弾く人から奥へ（白鍵の手前の端が y=0）、z = 上（白鍵の上面が z=0）。単位は m。
"""
from __future__ import annotations

from dataclasses import dataclass

LOW, HIGH = 21, 108                 # A0 .. C8
WHITE_W = 0.0235                    # 白鍵の幅（目安）
WHITE_L = 0.150                     # 白鍵の見えている長さ
BLACK_W = 0.0137
BLACK_L = 0.095
BLACK_H = 0.012                     # 黒鍵の上面が白鍵より高い分
GAP = 0.0008                        # 鍵と鍵のすき間
PIVOT_BEHIND = 0.10                 # 支点は見えている端からさらに奥（押し下げの角度を小さくするため）
TRAVEL = 0.010                      # 手前の端での押し下げの深さ
FORCE_REST = 0.5                    # 押し始めの力 [N]（手前の端で）
FORCE_BOTTOM = 0.8                  # 底での力 [N]
ON_FRAC, OFF_FRAC = 0.7, 0.4        # 押し下げのこの割合で note_on / note_off

_BLACK_PC = {1, 3, 6, 8, 10}


def is_black(pitch: int) -> bool:
    return pitch % 12 in _BLACK_PC


def white_index(pitch: int) -> int:
    """A0 を 0 とした白鍵の番号（黒鍵はその左の白鍵の番号）。"""
    n = 0
    for p in range(LOW, pitch):
        if not is_black(p):
            n += 1
    return n if not is_black(pitch) else n - 1


@dataclass(frozen=True)
class Key:
    pitch: int
    black: bool
    x: float          # 中心
    y0: float         # 手前の端
    y1: float         # 奥の端
    top: float        # 上面の z
    width: float

    @property
    def play_y(self) -> float:
        """指で押すのに向いた y（白鍵は黒鍵の手前、黒鍵は先の方）。"""
        return self.y0 + (0.025 if not self.black else 0.030)


def keys() -> list[Key]:
    out = []
    for p in range(LOW, HIGH + 1):
        wi = white_index(p)
        if is_black(p):
            x = (wi + 1) * WHITE_W
            out.append(Key(p, True, x, WHITE_L - BLACK_L, WHITE_L, BLACK_H, BLACK_W))
        else:
            x = (wi + 0.5) * WHITE_W
            out.append(Key(p, False, x, 0.0, WHITE_L, 0.0, WHITE_W))
    return out


KEYS = {k.pitch: k for k in keys()}
WIDTH = (white_index(HIGH) + 1) * WHITE_W
