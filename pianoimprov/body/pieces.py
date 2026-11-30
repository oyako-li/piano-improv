"""練習と検査の材料：Amane の作曲から曲を作る（好みは初期値、seed で決まる）。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from ..composer import Composer
from ..taste import Taste


def piece(seed: int, n: int = 1) -> list[tuple]:
    """seed の作曲で n 曲。(t, dur, pitch, vel, part) の並び（秒、曲の頭から続けて）。"""
    t = Taste(Path(tempfile.mkdtemp(prefix="amane-body-")), seed)
    comp = Composer(t.sample_piece, t.sample_section, seed)
    out, off, done = [], 0.0, 0
    while done < n:
        sec = comp.next_section()
        for x in sec.notes:
            out.append((off + x.t, x.dur, x.pitch, x.vel, x.part))
        off += sec.duration
        if sec.part == "outro":
            done += 1
    out.sort()
    return out
