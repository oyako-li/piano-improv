"""MuJoCo の場面：88 鍵と体（段 0 は簡略の両手）。

段 0 の手（`SIMPLE_HANDS`）は人の手のまねではなく、学び続けるループを先に作るための簡略の体：
  手    ：横（x）・前後（y）・高さ（z）に滑る
  指 5 本：横の開き（滑る）・前後の伸び（滑る）・押し下げ（付け根の蝶番）
段 1 で自作の腕の双子（3D モデル → MJCF）に差し替える。差し替えるのは `BodySpec` と `build()` の手の部分だけ。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import mujoco
import numpy as np

from . import keyboard as K

FINGERS = ("thumb", "index", "middle", "ring", "pinky")


@dataclass(frozen=True)
class BodySpec:
    name: str = "simple-hands-v0"
    knuckle_z: float = 0.045        # 指の付け根の高さ（白鍵の上面から）
    knuckle_y: float = -0.030       # 指の付け根の前後（白鍵の手前の端から）
    finger_len: float = 0.070
    tip_r: float = 0.008
    spacing: float = 0.026          # 指の付け根の間隔
    abd: tuple[float, ...] = (0.030, 0.013, 0.013, 0.013, 0.030)   # 指ごとの横の開きの幅（±）
    ext: tuple[float, float] = (-0.030, 0.080)                     # 前後の伸び
    flex: tuple[float, float] = (-0.4, 1.2)                         # 押し下げの角度（+ で指先が下がる）
    hand_mass: float = 0.35
    finger_mass: float = 0.02
    # 速さの上限（実機のモーターに合わせて段 1 で決める。制御の側で目標の変化をこの速さで頭打ちにする）
    v_hand: float = 1.5             # m/s
    v_finger: float = 0.6           # m/s（開き・伸び）
    w_flex: float = 25.0            # rad/s
    hands: tuple[str, ...] = ("lh", "rh")

    def finger_offset(self, hand: str, k: int) -> float:
        """手の中心から指 k の付け根までの x。右手は親指が左、左手は親指が右。"""
        s = (k - 2) * self.spacing
        return s if hand == "rh" else -s


SIMPLE_HANDS = BodySpec()


def _key_xml(k: K.Key) -> str:
    pivot_y = K.WHITE_L + K.PIVOT_BEHIND
    lf = pivot_y - k.y0                                  # 支点から手前の端まで
    theta = K.TRAVEL / lf
    stiff = (K.FORCE_BOTTOM - K.FORCE_REST) * lf / theta
    sref = -K.FORCE_REST * lf / stiff
    h = 0.020
    w = k.width - K.GAP
    cy = (k.y0 + k.y1) / 2 - pivot_y
    rgba = "0.06 0.06 0.07 1" if k.black else "0.94 0.93 0.90 1"
    mass = 0.03 if k.black else 0.06
    return f"""
    <body name="key{k.pitch}" pos="{k.x:.5f} {pivot_y:.5f} {k.top:.5f}" gravcomp="1">
      <joint name="key{k.pitch}" type="hinge" axis="1 0 0" range="0 {theta:.5f}" limited="true"
             stiffness="{stiff:.4f}" springref="{sref:.5f}" damping="0.004" armature="1e-4" solreflimit="0.004 1"/>
      <geom type="box" size="{w/2:.5f} {(k.y1-k.y0)/2:.5f} {h/2:.5f}" pos="0 {cy:.5f} {-h/2:.5f}"
            mass="{mass}" rgba="{rgba}" contype="2" conaffinity="0" friction="0.8 0.01 0.001"/>
    </body>"""


def _hand_xml(spec: BodySpec, hand: str) -> str:
    x0 = K.WIDTH * (0.35 if hand == "lh" else 0.65)
    fingers = []
    for k, name in enumerate(FINGERS):
        off = spec.finger_offset(hand, k)
        L = spec.finger_len * (0.8 if k == 0 else 0.9 if k == 4 else 1.0)
        a = spec.abd[k]
        fingers.append(f"""
        <body name="{hand}_{name}" pos="{off:.4f} 0 0" gravcomp="1">
          <joint name="{hand}_{name}_abd" type="slide" axis="1 0 0" range="{-a} {a}" damping="0.5" armature="0.01"/>
          <joint name="{hand}_{name}_ext" type="slide" axis="0 1 0" range="{spec.ext[0]} {spec.ext[1]}" damping="0.5" armature="0.01"/>
          <joint name="{hand}_{name}_flex" type="hinge" axis="-1 0 0" range="{spec.flex[0]} {spec.flex[1]}" damping="0.002" armature="1e-4"/>
          <geom type="capsule" fromto="0 0 0 0 {L:.4f} 0" size="{spec.tip_r*0.9:.4f}" mass="{spec.finger_mass}"
                rgba="0.85 0.72 0.62 1" contype="0" conaffinity="0"/>
          <geom name="{hand}_{name}_tip" type="sphere" pos="0 {L:.4f} 0" size="{spec.tip_r}" mass="0.002"
                rgba="0.9 0.76 0.66 1" contype="1" conaffinity="2" friction="0.8 0.01 0.001"/>
          <site name="{hand}_{name}_tip" pos="0 {L:.4f} 0" size="0.002"/>
        </body>""")
    return f"""
    <body name="{hand}" pos="0 {spec.knuckle_y} {spec.knuckle_z}" gravcomp="1">
      <joint name="{hand}_x" type="slide" axis="1 0 0" range="0 {K.WIDTH:.4f}" damping="2"/>
      <joint name="{hand}_y" type="slide" axis="0 1 0" range="-0.06 0.08" damping="2"/>
      <joint name="{hand}_z" type="slide" axis="0 0 1" range="-0.03 0.08" damping="2"/>
      <geom type="box" size="0.05 0.04 0.012" pos="0 -0.035 0.004" mass="{spec.hand_mass}"
            rgba="0.85 0.72 0.62 1" contype="0" conaffinity="0"/>
      {''.join(fingers)}
    </body>""", x0


def _actuators(spec: BodySpec, hand: str) -> str:
    m = spec.hand_mass + 5 * spec.finger_mass
    kp_h = 4000.0
    kv_h = 2 * np.sqrt(kp_h * m)
    lines = [f'<position name="{hand}_{ax}" joint="{hand}_{ax}" kp="{kp_h}" kv="{kv_h:.2f}" '
             f'ctrlrange="{lo} {hi}" ctrllimited="true"/>'
             for ax, lo, hi in (("x", 0, K.WIDTH), ("y", -0.06, 0.08), ("z", -0.03, 0.08))]
    for k, name in enumerate(FINGERS):
        a = spec.abd[k]
        lines.append(f'<position name="{hand}_{name}_abd" joint="{hand}_{name}_abd" kp="300" kv="5" ctrlrange="{-a} {a}" ctrllimited="true"/>')
        lines.append(f'<position name="{hand}_{name}_ext" joint="{hand}_{name}_ext" kp="300" kv="5" ctrlrange="{spec.ext[0]} {spec.ext[1]}" ctrllimited="true"/>')
        lines.append(f'<position name="{hand}_{name}_flex" joint="{hand}_{name}_flex" kp="3" kv="0.04" ctrlrange="{spec.flex[0]} {spec.flex[1]}" ctrllimited="true"/>')
    return "\n    ".join(lines)


def build(spec: BodySpec = SIMPLE_HANDS) -> tuple[mujoco.MjModel, dict]:
    keys = "".join(_key_xml(k) for k in K.keys())
    hands, acts, home = [], [], {}
    for h in spec.hands:
        xml, x0 = _hand_xml(spec, h)
        hands.append(xml)
        acts.append(_actuators(spec, h))
        home[h] = x0
    xml = f"""
<mujoco model="amane-{spec.name}">
  <compiler angle="radian"/>
  <option timestep="0.002" integrator="implicitfast" gravity="0 0 -9.81"/>
  <visual><global offwidth="1280" offheight="720"/><quality shadowsize="2048"/></visual>
  <asset>
    <texture name="sky" type="skybox" builtin="gradient" rgb1="0.10 0.12 0.16" rgb2="0.02 0.02 0.03" width="64" height="64"/>
    <material name="case" rgba="0.07 0.09 0.12 1" specular="0.6" shininess="0.8"/>
  </asset>
  <worldbody>
    <light pos="{K.WIDTH/2} -0.6 1.2" dir="0 0.5 -1" diffuse="0.9 0.9 0.9" castshadow="true"/>
    <light pos="{K.WIDTH/2} 0.8 1.0" dir="0 -0.5 -1" diffuse="0.3 0.3 0.35"/>
    <geom type="box" size="{K.WIDTH/2+0.04} 0.2 0.03" pos="{K.WIDTH/2} 0.15 -0.055" material="case" contype="0" conaffinity="0"/>
    <geom type="box" size="{K.WIDTH/2+0.04} 0.04 0.05" pos="{K.WIDTH/2} {K.WHITE_L+0.05} 0.03" material="case" contype="0" conaffinity="0"/>
    <camera name="front" pos="{K.WIDTH/2} -0.9 0.75" xyaxes="1 0 0 0 0.62 0.78" fovy="45"/>
    <camera name="close" pos="{K.WIDTH*0.6} -0.35 0.30" xyaxes="1 0 0 0 0.62 0.78" fovy="45"/>
    {keys}
    {''.join(hands)}
  </worldbody>
  <actuator>
    {''.join(acts)}
  </actuator>
</mujoco>"""
    model = mujoco.MjModel.from_xml_string(xml)
    return model, {"home": home, "xml": xml}


class Index:
    """名前で関節・アクチュエータ・鍵を引く。"""

    def __init__(self, model: mujoco.MjModel, spec: BodySpec):
        self.spec = spec
        self.key_q = np.array([model.joint(f"key{p}").qposadr[0] for p in range(K.LOW, K.HIGH + 1)])
        self.key_v = np.array([model.joint(f"key{p}").dofadr[0] for p in range(K.LOW, K.HIGH + 1)])
        self.key_travel = np.array([model.jnt_range[model.joint(f"key{p}").id][1] for p in range(K.LOW, K.HIGH + 1)])
        self.act = {model.actuator(i).name: i for i in range(model.nu)}
        self.qadr = {model.joint(i).name: model.joint(i).qposadr[0] for i in range(model.njnt)}
        self.tip = {(h, k): model.site(f"{h}_{n}_tip").id for h in spec.hands for k, n in enumerate(FINGERS)}
