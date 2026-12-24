#!/usr/bin/env python3
"""Animated ASCII Christmas tree builder for the terminal.

Supports two visual styles (switchable via --style or pressing 'm' live):
  - 3d      (default) Z-buffered rotating 3D volumetric multi-tiered pine tree
            with frosted snow-dusted bough tips, glowing 5-pointed golden star,
            spiraling crimson ribbon garland, twinkling lights & ornaments,
            circular shimmering icy-blue snow floor, and 4 wrapped 3D presents.
  - classic Flat-perspective progressive ASCII pine tree with warm cedar trunk,
            receding horizontal snowfield horizon, glass ornaments, twinkling
            string lights with ambient foliage glow, and golden star topper.

Zero external dependencies — runs on Python 3.9+ in any TrueColor terminal.

Controls while running:
  m       Switch style between 3D (presents & rotating tiers) and Classic
  r       Replay build animation from the start
  p       Toggle 3D rotation (3D style)
  g       Toggle red ribbon garland & presents (3D style)
  l       Toggle twinkling lights
  o       Toggle glass ornaments
  s       Toggle falling snow
  space   Pause / resume animation
  q / Esc Quit
"""

from __future__ import annotations

import argparse
import math
import os
import random
import select
import shutil
import signal
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

try:
    import termios
    import tty
except ImportError:  # Windows fallback
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]


# Cell kind constants
TRUNK = 0
PINE = 1
GLASS = 2
BULB = 3
STAR = 4
GARLAND = 5
GIFT = 6
FLOOR = 7

RGB = tuple[int, int, int]
BG_NIGHT: RGB = (3, 5, 8)

# Pine foliage glyphs ordered from densest core to wispier tips
CORE_PINE_GLYPHS = "#%&WVX"
MID_PINE_GLYPHS = "WVXvx%&*#"
EDGE_PINE_GLYPHS = "xv*.-+xV"

# Ornament and bulb palettes
GLASS_PALETTE: list[tuple[str, RGB]] = [
    ("@", (250, 68, 86)),    # ruby red
    ("O", (255, 212, 72)),   # burnished gold
    ("0", (88, 188, 255)),   # ice sapphire
    ("O", (242, 92, 192)),   # berry magenta
    ("@", (236, 244, 255)),  # frosted pearl
    ("o", (255, 112, 74)),   # vermilion
]

BULB_PALETTE: list[RGB] = [
    (255, 236, 132),  # warm incandescent gold
    (255, 96, 96),    # festive crimson
    (108, 248, 226),  # glacial cyan
    (255, 184, 82),   # amber glow
    (255, 250, 214),  # warm white
]


def clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def clamp_int(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, v))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgb(c1: RGB, c2: RGB, t: float) -> RGB:
    t = clamp(t, 0.0, 1.0)
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def scale_rgb(c: RGB, factor: float) -> RGB:
    return (
        min(255, max(0, int(c[0] * factor))),
        min(255, max(0, int(c[1] * factor))),
        min(255, max(0, int(c[2] * factor))),
    )


class Grid:
    """2D character, TrueColor, and optional Z-depth frame buffer."""

    def __init__(self, width: int, height: int, bg: RGB = BG_NIGHT) -> None:
        self.width = width
        self.height = height
        self.bg = bg
        self.size = width * height
        self.glyphs: list[str] = [" "] * self.size
        self.inks: list[RGB] = [bg] * self.size
        self.zbuf: list[float] = [-1e9] * self.size

    def clear(self) -> None:
        bg = self.bg
        size = self.size
        self.glyphs = [" "] * size
        self.inks = [bg] * size
        self.zbuf = [-1e9] * size

    def put(self, x: int, y: int, glyph: str, ink: RGB) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            idx = y * self.width + x
            self.glyphs[idx] = glyph
            self.inks[idx] = ink

    def put_z(self, x: int, y: int, z: float, glyph: str, ink: RGB) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            idx = y * self.width + x
            if z >= self.zbuf[idx]:
                self.zbuf[idx] = z
                self.glyphs[idx] = glyph
                self.inks[idx] = ink

    def put_idx(self, idx: int, glyph: str, ink: RGB) -> None:
        self.glyphs[idx] = glyph
        self.inks[idx] = ink

    def to_ansi(self, origin_move: bool = True) -> str:
        """Encode the entire frame as a single compact TrueColor ANSI string."""
        br, bg, bb = self.bg
        out: list[str] = []
        if origin_move:
            out.append("\033[H")
        out.append(f"\033[48;2;{br};{bg};{bb}m")

        w = self.width
        h = self.height
        glyphs = self.glyphs
        inks = self.inks
        last_ink: Optional[RGB] = None

        for y in range(h):
            row_start = y * w
            row_end = row_start + w
            if y > 0:
                out.append("\r\n" if not origin_move else "\n")
            for idx in range(row_start, row_end):
                ch = glyphs[idx]
                if ch == " ":
                    out.append(" ")
                    continue
                ink = inks[idx]
                if ink != last_ink:
                    out.append(f"\033[38;2;{ink[0]};{ink[1]};{ink[2]}m")
                    last_ink = ink
                out.append(ch)
        out.append("\033[0m")
        return "".join(out)


# ==============================================================================
# CLASSIC STYLE (Flat perspective pine tree + receding snowfield horizon)
# ==============================================================================


@dataclass
class Snowflake:
    x: float
    y: float
    vx: float
    vy: float
    sway_amp: float
    sway_freq: float
    phase: float
    layer: int  # 0=far, 1=mid, 2=near
    glyph: str
    ink: RGB


class Snow:
    """Starry winter sky, receding horizontal snowfield ground, and parallax snowfall."""

    def __init__(
        self,
        width: int,
        height: int,
        horizon_y: int,
        rng: random.Random,
        draw_horizon_ground: bool = True,
    ) -> None:
        self.width = width
        self.height = height
        self.horizon_y = horizon_y
        self.draw_horizon_ground = draw_horizon_ground
        self.enabled = True

        sky_limit = horizon_y - 1 if draw_horizon_ground else height
        self.stars: list[tuple[int, int, str, RGB, float]] = []
        star_count = max(32, (width * max(1, sky_limit)) // 46)
        for _ in range(star_count):
            sx = rng.randrange(width)
            sy = rng.randrange(max(1, sky_limit))
            bright = rng.random()
            if bright > 0.78:
                ch = "*"
                col = (214, 226, 244)
            elif bright > 0.44:
                ch = "+"
                col = (146, 160, 180)
            else:
                ch = "."
                col = (98, 110, 128)
            self.stars.append((sx, sy, ch, col, rng.uniform(0.0, math.tau)))

        self.ground_sparkles: list[tuple[int, int, str, RGB, float]] = []
        self.ground_grid: list[tuple[int, str, RGB]] = []
        if draw_horizon_ground:
            ground_rows = max(1, height - horizon_y)
            sparkle_count = max(24, (width * ground_rows) // 45)
            for _ in range(sparkle_count):
                gx = rng.randrange(width)
                gy = rng.randrange(horizon_y, height)
                depth = (gy - horizon_y) / max(1, ground_rows - 1)
                ch = "*" if rng.random() > 0.58 else "+"
                lum = int(lerp(150, 240, depth))
                self.ground_sparkles.append(
                    (gx, gy, ch, (lum, lum + 5, min(255, lum + 14)), rng.uniform(0.0, math.tau))
                )

            cx = width / 2.0
            for y in range(horizon_y, height):
                depth = (y - horizon_y) / max(1, ground_rows - 1)
                step = 2
                row_offset = y % 2
                base_lum = lerp(58, 108, depth ** 0.80)
                for x in range(width):
                    if (x + row_offset) % step != 0:
                        continue
                    dist_center = abs(x - cx) / max(1.0, width * 0.34)
                    shadow = 1.0
                    if depth > 0.58 and dist_center < 0.75:
                        shadow = lerp(0.58, 1.0, dist_center / 0.75)
                    drift = 0.90 + 0.14 * math.sin(x * 0.12 + y * 0.38)
                    lum = int(clamp(base_lum * drift * shadow + rng.uniform(-5, 5), 34, 145))
                    if depth < 0.22:
                        ch = "." if (x // 2 + y) % 3 != 0 else "-"
                    elif depth < 0.65:
                        ch = "-" if (x // 2 + y) % 2 == 0 else "."
                    else:
                        ch = "-" if rng.random() < 0.55 else "."
                    self.ground_grid.append(
                        (y * width + x, ch, (lum, lum + 4, min(255, lum + 10)))
                    )

        # Multi-layer falling snowflakes
        self.flakes: list[Snowflake] = []
        flake_count = max(58, (width * height) // 36)
        for _ in range(flake_count):
            r = rng.random()
            if r < 0.44:
                layer = 0
                vy = rng.uniform(1.8, 3.2)
                vx = rng.uniform(-0.4, 0.7)
                glyph = "."
                lum = rng.randint(108, 148)
                ink = (lum, lum + 6, lum + 16)
            elif r < 0.78:
                layer = 1
                vy = rng.uniform(3.4, 5.2)
                vx = rng.uniform(-0.6, 1.1)
                glyph = "+" if rng.random() < 0.58 else "."
                lum = rng.randint(168, 214)
                ink = (lum, lum + 6, min(255, lum + 16))
            else:
                layer = 2
                vy = rng.uniform(5.2, 7.6)
                vx = rng.uniform(-0.8, 1.6)
                glyph = "*"
                lum = rng.randint(226, 250)
                ink = (lum, min(255, lum + 4), 255)
            self.flakes.append(
                Snowflake(
                    x=rng.uniform(0, width),
                    y=rng.uniform(0, height),
                    vx=vx,
                    vy=vy,
                    sway_amp=rng.uniform(0.6, 2.2),
                    sway_freq=rng.uniform(0.5, 1.3),
                    phase=rng.uniform(0.0, math.tau),
                    layer=layer,
                    glyph=glyph,
                    ink=ink,
                )
            )

    def fill(self, frame: Grid, t: float) -> None:
        """Render the starry night sky, optional horizon ground, and background snowfall."""
        if self.draw_horizon_ground:
            put_idx = frame.put_idx
            for idx, ch, col in self.ground_grid:
                put_idx(idx, ch, col)
            for gx, gy, ch, col, phase in self.ground_sparkles:
                tw = 0.62 + 0.38 * math.sin(t * 2.1 + phase)
                frame.put(gx, gy, ch, (int(col[0] * tw), int(col[1] * tw), int(col[2] * tw)))

        for sx, sy, ch, col, phase in self.stars:
            tw = 0.68 + 0.32 * math.sin(t * 1.8 + phase)
            frame.put(sx, sy, ch, (int(col[0] * tw), int(col[1] * tw), int(col[2] * tw)))

        if self.enabled:
            self._draw_flakes(frame, t, max_layer=1)

    def fill_foreground(self, frame: Grid, t: float) -> None:
        """Render sparse near-camera snowflakes drifting in front of the tree."""
        if self.enabled:
            self._draw_flakes(frame, t, min_layer=2)

    def _draw_flakes(
        self, frame: Grid, t: float, min_layer: int = 0, max_layer: int = 2
    ) -> None:
        w = self.width
        h = self.height
        for fl in self.flakes:
            if fl.layer < min_layer or fl.layer > max_layer:
                continue
            fx = (fl.x + fl.vx * t + math.sin(t * fl.sway_freq + fl.phase) * fl.sway_amp) % w
            fy = (fl.y + fl.vy * t) % h
            ix = int(fx)
            iy = int(fy)
            if fl.layer == 2:
                sh = 0.80 + 0.20 * math.sin(t * 4.5 + fl.phase)
                col = (int(fl.ink[0] * sh), int(fl.ink[1] * sh), int(fl.ink[2] * sh))
            else:
                col = fl.ink
            frame.put(ix, iy, fl.glyph, col)


@dataclass
class Tree:
    """Data-oriented representation of all cells in the Classic 2D ASCII tree."""

    width: int
    height: int
    horizon_y: int
    top_y: int
    base_y: int
    trunk_bottom_y: int
    center_x: float

    cells: list[int] = field(default_factory=list)
    xs: list[int] = field(default_factory=list)
    ys: list[int] = field(default_factory=list)
    born: list[float] = field(default_factory=list)
    kind: list[int] = field(default_factory=list)
    glyph: list[str] = field(default_factory=list)
    ink: list[RGB] = field(default_factory=list)
    phase: list[float] = field(default_factory=list)
    pine_by_pos: dict[tuple[int, int], int] = field(default_factory=dict)

    @classmethod
    def generate(
        cls,
        width: int,
        height: int,
        rng: random.Random,
        decorate: bool = True,
    ) -> "Tree":
        """Procedurally construct an organic tiered ASCII pine tree, trunk, ornaments, lights, and star."""
        center_x = (width - 1) / 2.0

        top_margin = max(4, int(round(height * 0.13)))
        trunk_h = max(3, min(7, int(round(height * 0.115))))
        bottom_margin = max(2, int(round(height * 0.045)))

        trunk_bottom_y = height - 1 - bottom_margin
        base_y = trunk_bottom_y - trunk_h
        top_y = top_margin
        foliage_h = max(12, base_y - top_y + 1)

        horizon_y = clamp_int(int(round(height * 0.56)), top_y + foliage_h // 3, base_y - 2)

        tree = cls(
            width=width,
            height=height,
            horizon_y=horizon_y,
            top_y=top_y,
            base_y=base_y,
            trunk_bottom_y=trunk_bottom_y,
            center_x=center_x,
        )

        max_half_w = max(8.0, min(width * 0.36, foliage_h * 1.02))

        # 1. Wooden trunk (t = 0.35s .. 0.95s)
        trunk_half_w = max(2, min(3, int(round(max_half_w * 0.105))))
        for row_idx in range(trunk_h + 1):
            y = trunk_bottom_y - row_idx
            progress = row_idx / max(1, trunk_h)
            w_left = trunk_half_w
            w_right = trunk_half_w
            if row_idx == trunk_h:
                w_left = max(1, trunk_half_w - 1)
                w_right = max(1, trunk_half_w - 1)
            for dx in range(-w_left, w_right + 1):
                x = int(round(center_x)) + dx
                if not (0 <= x < width and 0 <= y < height):
                    continue
                if dx == 0 and row_idx < trunk_h and rng.random() < 0.78:
                    born = 0.35 + progress * 0.55 + rng.uniform(0.0, 0.08)
                    tree._add_cell(x, y, born, TRUNK, " ", BG_NIGHT, rng.uniform(0.0, math.tau))
                    continue
                if abs(dx) == trunk_half_w and row_idx == trunk_h - 1 and rng.random() < 0.35:
                    continue

                if dx == -w_left:
                    ch = "|" if row_idx < trunk_h - 1 else rng.choice([".", "-", "H"])
                elif dx == w_right:
                    ch = "H" if rng.random() < 0.75 else "|"
                else:
                    ch = "H"

                shade = clamp(
                    1.0 - abs(dx + 0.35) / (trunk_half_w + 1.4) + rng.uniform(-0.12, 0.12),
                    0.15,
                    1.0,
                )
                col = lerp_rgb((106, 62, 34), (214, 144, 84), shade)
                born = 0.35 + progress * 0.55 + rng.uniform(0.0, 0.10)
                tree._add_cell(x, y, born, TRUNK, ch, col, rng.uniform(0.0, math.tau))

        # 2. Organic tiered pine foliage (t = 0.90s .. 4.10s)
        num_tiers = max(4, min(7, foliage_h // 5))
        pine_coords: list[tuple[int, int, float, float]] = []

        for row in range(foliage_h):
            y = top_y + row
            u = row / max(1, foliage_h - 1)
            cone_w = lerp(3.4, max_half_w, u ** 1.08)

            tier_pos = (u * num_tiers) % 1.0
            scallop = 1.0 + 0.13 * (tier_pos ** 1.35) - 0.06
            scallop = lerp(1.0, scallop, min(1.0, u * 4.5))

            row_jitter_l = rng.uniform(-1.3, 1.4) * (0.35 + 0.65 * u)
            row_jitter_r = rng.uniform(-1.3, 1.4) * (0.35 + 0.65 * u)

            half_l = max(2.2, cone_w * scallop + row_jitter_l)
            half_r = max(2.2, cone_w * scallop + row_jitter_r)

            x_min = max(1, int(math.floor(center_x - half_l - 1.0)))
            x_max = min(width - 2, int(math.ceil(center_x + half_r + 1.0)))

            for x in range(x_min, x_max + 1):
                dx = x - center_x
                local_half = half_l if dx < 0 else half_r
                r_norm = abs(dx) / max(1.0, local_half)

                if r_norm > 1.0 + rng.uniform(-0.10, 0.11):
                    continue

                if row >= foliage_h - 2:
                    fray = 0.14 if row == foliage_h - 2 else 0.34
                    if abs(dx) < trunk_half_w + 2.5:
                        fray *= 0.40
                    if rng.random() < fray + 0.24 * r_norm:
                        continue

                if r_norm > 0.90 and rng.random() < (r_norm - 0.87) * 2.1:
                    continue

                if 0.30 < r_norm < 0.85 and rng.random() < 0.008:
                    continue

                if row >= foliage_h - 1 or r_norm > 0.86:
                    ch = rng.choice(EDGE_PINE_GLYPHS)
                elif r_norm > 0.56:
                    ch = rng.choice(MID_PINE_GLYPHS)
                else:
                    ch = rng.choice(CORE_PINE_GLYPHS)

                nx = clamp(dx / max(1.0, local_half), -1.0, 1.0)
                nz = math.sqrt(max(0.06, 1.0 - nx * nx * 0.78))
                key_light = clamp(0.54 * nz - 0.22 * nx + 0.22 * (1.0 - u), 0.0, 1.0)
                tier_light = 0.80 + 0.20 * tier_pos
                lum = clamp(key_light * tier_light + rng.uniform(-0.16, 0.22), 0.0, 1.0)

                if lum < 0.48:
                    col = lerp_rgb((28, 86, 44), (62, 164, 78), lum / 0.48)
                else:
                    col = lerp_rgb((62, 164, 78), (138, 232, 144), (lum - 0.48) / 0.52)

                if row <= 1 and rng.random() < 0.28:
                    col = lerp_rgb(col, (212, 246, 222), 0.55)

                build_u = 1.0 - u
                born = 0.92 + build_u * 3.05 + r_norm * 0.22 + rng.uniform(-0.12, 0.14)
                idx_in_tree = tree._add_cell(
                    x, y, max(0.85, born), PINE, ch, col, rng.uniform(0.0, math.tau)
                )
                tree.pine_by_pos[(x, y)] = idx_in_tree
                pine_coords.append((x, y, u, r_norm))

        if not decorate:
            return tree

        # 3. Glass ornaments (t = 4.45s .. 5.75s)
        candidates = [
            (x, y, u, r_norm)
            for (x, y, u, r_norm) in pine_coords
            if 0.14 <= u <= 0.90 and r_norm <= 0.78
        ]
        rng.shuffle(candidates)

        placed_ornaments: list[tuple[int, int]] = []
        target_ornaments = max(10, min(42, len(candidates) // 26))
        min_dist_sq = 13.5

        for x, y, u, _r in candidates:
            if len(placed_ornaments) >= target_ornaments:
                break
            if any((x - ox) ** 2 + ((y - oy) * 1.9) ** 2 < min_dist_sq for ox, oy in placed_ornaments):
                continue
            placed_ornaments.append((x, y))
            ch, col = rng.choice(GLASS_PALETTE)
            born = 4.45 + (1.0 - u) * 1.15 + rng.uniform(0.0, 0.25)
            tree._add_cell(x, y, born, GLASS, ch, col, rng.uniform(0.0, math.tau))

        ornament_set = set(placed_ornaments)

        # 4. String lights / bulbs (t = 5.65s .. 7.15s)
        garland_strands = max(3, min(6, foliage_h // 6))
        placed_bulbs: set[tuple[int, int]] = set()
        bulb_sequence: list[tuple[int, int, float]] = []

        for strand in range(garland_strands):
            u_start = lerp(0.14, 0.80, strand / max(1, garland_strands - 1))
            u_end = min(0.93, u_start + 0.15)
            steps = max(9, int(max_half_w * (0.28 + 0.72 * u_start) * 0.55))
            for s in range(steps):
                frac = s / max(1, steps - 1)
                sag = math.sin(frac * math.pi) * 0.045
                u_cur = lerp(u_start, u_end, frac) + sag
                y = top_y + int(round(u_cur * (foliage_h - 1)))
                cone_w = lerp(3.4, max_half_w, clamp(u_cur, 0.0, 1.0) ** 1.08)
                x = int(round(center_x + lerp(-cone_w * 0.78, cone_w * 0.78, frac)))
                if (x, y) not in tree.pine_by_pos:
                    continue
                if (x, y) in ornament_set or (x, y) in placed_bulbs:
                    continue
                if any((x + dx, y + dy) in placed_bulbs for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                    continue
                placed_bulbs.add((x, y))
                order = (garland_strands - 1 - strand) / max(1, garland_strands) + frac * 0.25
                bulb_sequence.append((x, y, order))

        for idx_b, (x, y, order) in enumerate(bulb_sequence):
            col = BULB_PALETTE[idx_b % len(BULB_PALETTE)]
            born = 5.65 + order * 1.25 + rng.uniform(0.0, 0.08)
            tree._add_cell(x, y, born, BULB, "*", col, rng.uniform(0.0, math.tau))

        # 5. Radiant star topper (t = 6.95s .. 7.55s)
        star_cx = int(round(center_x))
        star_cy = max(2, top_y - 2)
        star_pattern: list[tuple[int, int, str, RGB, float]] = [
            (0, 0, "*", (255, 254, 224), 0.00),
            (-1, 0, "-", (255, 230, 126), 0.14),
            (1, 0, "-", (255, 230, 126), 0.14),
            (0, -1, "|", (255, 234, 136), 0.16),
            (0, 1, "|", (255, 222, 112), 0.16),
            (-1, -1, "\\", (255, 214, 98), 0.26),
            (1, -1, "/", (255, 214, 98), 0.26),
            (-1, 1, "/", (255, 214, 98), 0.26),
            (1, 1, "\\", (255, 214, 98), 0.26),
            (-2, 0, ".", (255, 218, 118), 0.36),
            (2, 0, ".", (255, 218, 118), 0.36),
            (0, -2, ".", (255, 218, 118), 0.36),
        ]
        for dx, dy, ch, col, delay in star_pattern:
            sx = star_cx + dx
            sy = star_cy + dy
            if 0 <= sx < width and 0 <= sy < height:
                tree._add_cell(sx, sy, 6.95 + delay, STAR, ch, col, delay * 4.0)

        return tree

    def _add_cell(
        self,
        x: int,
        y: int,
        born: float,
        kind: int,
        glyph: str,
        ink: RGB,
        phase: float,
    ) -> int:
        idx = len(self.cells)
        self.cells.append(y * self.width + x)
        self.xs.append(x)
        self.ys.append(y)
        self.born.append(born)
        self.kind.append(kind)
        self.glyph.append(glyph)
        self.ink.append(ink)
        self.phase.append(phase)
        return idx


def visible(tree: Tree, t: float) -> tuple[list[int], list[int]]:
    """Return grid cell indices and tree-element IDs visible at time t."""
    cells: list[int] = []
    ids: list[int] = []
    t_cells = tree.cells
    t_born = tree.born
    for i, b in enumerate(t_born):
        if b <= t:
            cells.append(t_cells[i])
            ids.append(i)
    return cells, ids


def render_frame(
    frame: Grid,
    snow: Snow,
    tree: Tree,
    t: float,
    show_lights: bool = True,
    show_ornaments: bool = True,
) -> None:
    """Compose a complete Classic-style frame at animation time t."""
    frame.clear()
    snow.fill(frame, t)

    cells, ids = visible(tree, t)

    t_born = tree.born
    t_kind = tree.kind
    t_glyph = tree.glyph
    t_ink = tree.ink
    t_phase = tree.phase
    t_xs = tree.xs
    t_ys = tree.ys

    glow_map: dict[int, tuple[float, float, float]] = {}
    if show_lights:
        w = frame.width
        h = frame.height
        pine_by_pos = tree.pine_by_pos
        for i in ids:
            if t_kind[i] != BULB:
                continue
            age = t - t_born[i]
            fade_in = min(1.0, age / 0.35)
            twinkle = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 3.8 + t_phase[i]))
            intensity = fade_in * twinkle
            if intensity < 0.30:
                continue
            bx = t_xs[i]
            by = t_ys[i]
            br, bg, bb = t_ink[i]
            for dy in (-1, 0, 1):
                ny = by + dy
                if not (0 <= ny < h):
                    continue
                for dx in (-2, -1, 0, 1, 2):
                    if dx == 0 and dy == 0:
                        continue
                    nx = bx + dx
                    if not (0 <= nx < w):
                        continue
                    pine_id = pine_by_pos.get((nx, ny))
                    if pine_id is None:
                        continue
                    dist = math.hypot(dx * 0.7, dy * 1.25)
                    if dist > 1.65:
                        continue
                    falloff = (1.0 - dist / 1.75) * 0.38 * intensity
                    prev = glow_map.get(pine_id)
                    if prev is None:
                        glow_map[pine_id] = (br * falloff, bg * falloff, bb * falloff)
                    else:
                        glow_map[pine_id] = (
                            prev[0] + br * falloff,
                            prev[1] + bg * falloff,
                            prev[2] + bb * falloff,
                        )

    put_idx = frame.put_idx

    for cell_idx, i in zip(cells, ids):
        kind = t_kind[i]
        if kind == GLASS and not show_ornaments:
            continue
        if kind == BULB and not show_lights:
            continue

        age = t - t_born[i]
        ch = t_glyph[i]
        col = t_ink[i]
        ph = t_phase[i]

        if kind == TRUNK:
            if ch != " " and age < 0.25:
                flash = 1.0 - age / 0.25
                col = lerp_rgb(col, (245, 200, 130), flash * 0.55)
            put_idx(cell_idx, ch, col)

        elif kind == PINE:
            if age < 0.34:
                flash = 1.0 - age / 0.34
                if age < 0.09:
                    ch = "*" if ph > 3.1 else "+"
                col = lerp_rgb(col, (205, 248, 218), flash * 0.72)
            else:
                breeze = 0.94 + 0.06 * math.sin(t * 1.4 + ph)
                col = (int(col[0] * breeze), int(col[1] * breeze), int(col[2] * breeze))

            g = glow_map.get(i)
            if g is not None:
                col = (
                    min(255, int(col[0] + g[0])),
                    min(255, int(col[1] + g[1])),
                    min(255, int(col[2] + g[2])),
                )
            put_idx(cell_idx, ch, col)

        elif kind == GLASS:
            if age < 0.28:
                flash = 1.0 - age / 0.28
                ch = "*" if age < 0.10 else ch
                col = lerp_rgb(col, (255, 255, 255), flash * 0.85)
            else:
                glint = math.sin(t * 2.2 + ph) ** 16
                if glint > 0.78:
                    col = lerp_rgb(col, (255, 255, 255), (glint - 0.78) * 3.2)
            put_idx(cell_idx, ch, col)

        elif kind == BULB:
            fade_in = min(1.0, age / 0.30)
            wave = 0.5 + 0.5 * math.sin(t * 3.8 + ph)
            brightness = fade_in * (0.58 + 0.42 * wave)
            if brightness > 0.82:
                ch = "*"
                col = lerp_rgb(col, (255, 255, 248), (brightness - 0.82) * 3.6)
            elif brightness > 0.68:
                ch = "+"
                col = (int(col[0] * brightness), int(col[1] * brightness), int(col[2] * brightness))
            else:
                ch = "o"
                col = (int(col[0] * brightness), int(col[1] * brightness), int(col[2] * brightness))
            put_idx(cell_idx, ch, col)

        elif kind == STAR:
            fade_in = min(1.0, age / 0.35)
            pulse = 0.74 + 0.26 * math.sin(t * 4.2 - ph * 0.8)
            if ch == "*":
                col = lerp_rgb((255, 224, 110), (255, 255, 245), pulse)
                col = (int(col[0] * fade_in), int(col[1] * fade_in), int(col[2] * fade_in))
            else:
                s = fade_in * (0.55 + 0.45 * pulse)
                col = (int(col[0] * s), int(col[1] * s), int(col[2] * s))
            put_idx(cell_idx, ch, col)

    snow.fill_foreground(frame, t)


# ==============================================================================
# 3D VOLUMETRIC STYLE (Rotating multi-tiered frosted tree, snow disc, presents,
# spiraling crimson ribbon garland, twinkling lights, and glowing 5-point star)
# ==============================================================================


@dataclass
class Point3D:
    x: float
    y: float
    z: float
    nx: float
    ny: float
    nz: float
    born: float
    kind: int
    glyph: str
    ink: RGB
    phase: float
    billboard: bool = False  # True for star so it always faces camera cleanly


class Scene3D:
    """Z-buffered 3D rotating volumetric ASCII Christmas tree scene."""

    def __init__(
        self,
        width: int,
        height: int,
        rng: random.Random,
        decorate: bool = True,
        spin: bool = True,
    ) -> None:
        self.width = width
        self.height = height
        self.decorate = decorate
        self.spin = spin
        self.snow = Snow(width, height, horizon_y=height, rng=rng, draw_horizon_ground=False)

        # Scene world dimensions (Y = 0 at snow disc, tree spans Y = 0.24 .. 1.84)
        self.tree_height = 1.56
        self.base_y = 0.24
        self.apex_y = self.base_y + self.tree_height
        self.base_radius = 0.68
        self.floor_radius = 1.02

        # Camera looking slightly downward onto the glowing circular snow disc and presents
        self.cam_pitch = math.radians(17.5)
        self.cos_p = math.cos(self.cam_pitch)
        self.sin_p = math.sin(self.cam_pitch)
        self.cam_dist = 4.35
        self.look_y = 0.78

        # Calibrated projection scale so star (top) through snow disc front rim (bottom)
        # fits comfortably with clean black margins on every terminal aspect ratio
        self.scale_y = min((height * 0.90) / 2.58, ((width / 2.0) * 0.90) / 2.15)
        self.scale_x = self.scale_y * 2.02
        self.cx = (width - 1) / 2.0
        self.cy = height * 0.565

        self.points: list[Point3D] = []
        self._build_world(rng, decorate=decorate)

        # Swirling magic build-up sparkles
        self.swirl_sparks: list[tuple[float, float, float, float, RGB]] = []
        for _ in range(42):
            self.swirl_sparks.append(
                (
                    rng.uniform(0.0, math.tau),  # start angle
                    rng.uniform(0.0, 1.0),       # start progress
                    rng.uniform(0.32, 0.56),     # climb speed
                    rng.uniform(0.0, math.tau),  # twinkle phase
                    rng.choice([(255, 248, 200), (220, 238, 255), (255, 224, 128)]),
                )
            )

    def _build_world(self, rng: random.Random, decorate: bool) -> None:
        pts = self.points
        density_scale = clamp((self.width * self.height) / (96 * 46), 0.65, 1.45)

        # ------------------------------------------------------------------
        # 1. GLOWING 5-POINTED GOLDEN STAR TOPPER (builds first: t = 0.10s .. 0.65s)
        # ------------------------------------------------------------------
        star_y = self.apex_y + 0.165
        star_outer_r = 0.190
        star_inner_r = 0.052
        star_verts: list[tuple[float, float]] = []
        for k in range(10):
            ang = math.pi / 2.0 + k * math.pi / 5.0
            rad = star_outer_r if k % 2 == 0 else star_inner_r
            star_verts.append((math.cos(ang) * rad, math.sin(ang) * rad))

        def _point_in_star(px: float, py: float) -> bool:
            inside = False
            n = len(star_verts)
            j = n - 1
            for i in range(n):
                xi, yi = star_verts[i]
                xj, yj = star_verts[j]
                if ((yi > py) != (yj > py)) and (
                    px < (xj - xi) * (py - yi) / ((yj - yi) + 1e-12) + xi
                ):
                    inside = not inside
                j = i
            return inside

        steps_s = 16
        for sy_i in range(-steps_s, steps_s + 1):
            py = (sy_i / steps_s) * star_outer_r
            for sx_i in range(-steps_s, steps_s + 1):
                px = (sx_i / steps_s) * star_outer_r
                if not _point_in_star(px, py):
                    continue
                d_norm = math.hypot(px, py) / star_outer_r
                if d_norm < 0.30:
                    ch = "*"
                    col = (255, 255, 238)
                elif d_norm < 0.62:
                    ch = "#" if (sx_i + sy_i) % 2 == 0 else "*"
                    col = lerp_rgb((255, 248, 194), (255, 218, 92), (d_norm - 0.30) / 0.32)
                else:
                    ch = "+" if d_norm < 0.84 else "."
                    col = lerp_rgb((255, 214, 84), (242, 178, 52), (d_norm - 0.62) / 0.38)
                pts.append(
                    Point3D(
                        x=px,
                        y=star_y + py,
                        z=0.0,
                        nx=0.0,
                        ny=0.0,
                        nz=1.0,
                        born=0.10 + d_norm * 0.45,
                        kind=STAR,
                        glyph=ch,
                        ink=col,
                        phase=d_norm * 4.0 + rng.uniform(0.0, 1.5),
                        billboard=True,
                    )
                )

        # Soft golden shimmer halo around star tips
        for k in range(5):
            ang = math.pi / 2.0 + k * math.tau / 5.0
            for mult in (1.16, 1.32):
                pts.append(
                    Point3D(
                        x=math.cos(ang) * star_outer_r * mult,
                        y=star_y + math.sin(ang) * star_outer_r * mult,
                        z=0.0,
                        nx=0.0,
                        ny=0.0,
                        nz=1.0,
                        born=0.45 + (mult - 1.0),
                        kind=STAR,
                        glyph=".",
                        ink=(255, 228, 128),
                        phase=k * 1.1,
                        billboard=True,
                    )
                )

        # ------------------------------------------------------------------
        # 2. WOODEN TRUNK (solid cedar cylinder beneath lower tiers: t = 2.6s .. 3.3s)
        # ------------------------------------------------------------------
        trunk_r = 0.088
        trunk_pts = int(140 * density_scale)
        for _ in range(trunk_pts):
            ang = rng.uniform(0.0, math.tau)
            ty = rng.uniform(0.0, self.base_y + 0.10)
            tx = math.cos(ang) * trunk_r
            tz = math.sin(ang) * trunk_r
            ch = rng.choice(["H", "|", "H", "#"])
            col = lerp_rgb((92, 54, 30), (186, 122, 68), rng.uniform(0.2, 0.9))
            pts.append(
                Point3D(
                    x=tx,
                    y=ty,
                    z=tz,
                    nx=math.cos(ang),
                    ny=0.0,
                    nz=math.sin(ang),
                    born=2.75 + (1.0 - ty / (self.base_y + 0.10)) * 0.50,
                    kind=TRUNK,
                    glyph=ch,
                    ink=col,
                    phase=rng.uniform(0.0, math.tau),
                )
            )

        # ------------------------------------------------------------------
        # 3. VOLUMETRIC MULTI-TIERED FROSTED PINE FOLIAGE (t = 0.55s .. 3.55s)
        #    7 distinct sculpted spruce/fir whorls with frosted white-mint tips!
        # ------------------------------------------------------------------
        num_tiers = 7
        total_pine = int(4500 * density_scale)

        for _ in range(total_pine):
            u = rng.random() ** 0.65  # 0 at apex, 1 at lowest bough
            tier_f = u * num_tiers
            tier_idx = min(num_tiers - 1, int(tier_f))
            tier_pos = tier_f - tier_idx  # 0 = shadowed recess under tier above, 1 = wide frosted outer skirt

            # Dramatic layered spruce/fir tier silhouette matching the reference reel
            base_cone_r = lerp(0.04, self.base_radius, u ** 0.94)
            tier_flare = lerp(0.32, 1.16, tier_pos ** 0.72)
            if tier_idx == 0:
                tier_flare = lerp(0.42, 1.08, tier_pos ** 0.85)

            theta = rng.uniform(0.0, math.tau)
            lobes = 6 + tier_idx // 2
            lobe_mod = 1.0 + 0.16 * math.cos(lobes * theta + tier_idx * 1.42)

            outer_r = base_cone_r * tier_flare * lobe_mod
            # Bias points strongly toward the lush outer bough mantle
            radial_frac = 0.45 + 0.55 * (rng.random() ** 0.36)
            r = outer_r * radial_frac

            # Natural downward drooping bough tips
            droop = -0.082 * (radial_frac ** 1.55) * (0.35 + 0.65 * u) * tier_pos
            y = self.apex_y - u * self.tree_height + droop + rng.uniform(-0.010, 0.010)
            if y < self.base_y - 0.02:
                y = self.base_y - 0.02

            x = math.cos(theta) * r
            z = math.sin(theta) * r

            nx = math.cos(theta) * 0.90
            nz = math.sin(theta) * 0.90
            ny = 0.44 if tier_pos < 0.72 else 0.16

            # Crisp snow-dusted frosted highlight tips along the outer edges of each tier
            frost = 0.0
            if radial_frac > 0.85 and tier_pos > 0.62:
                if rng.random() < 0.58:
                    frost = rng.uniform(0.48, 0.95)
            elif radial_frac > 0.91 and rng.random() < 0.28:
                frost = rng.uniform(0.32, 0.72)

            # Deep recess shadow -> lush mid pine -> bright emerald outer needles
            depth_shade = clamp(
                0.20 + 0.44 * radial_frac + 0.36 * tier_pos + rng.uniform(-0.10, 0.12),
                0.0,
                1.0,
            )
            if depth_shade < 0.48:
                col = lerp_rgb((16, 60, 30), (48, 150, 68), depth_shade / 0.48)
            else:
                col = lerp_rgb((48, 150, 68), (112, 214, 122), (depth_shade - 0.48) / 0.52)

            if frost > 0.0:
                col = lerp_rgb(col, (232, 248, 255), frost)

            if frost > 0.58:
                ch = rng.choice(["*", "+", ".", "x", "v"])
            elif radial_frac > 0.84:
                ch = rng.choice(EDGE_PINE_GLYPHS)
            elif radial_frac > 0.60:
                ch = rng.choice(MID_PINE_GLYPHS)
            else:
                ch = rng.choice(CORE_PINE_GLYPHS)

            born = 0.55 + u * 2.85 + radial_frac * 0.15 + rng.uniform(-0.08, 0.10)
            pts.append(
                Point3D(
                    x=x,
                    y=y,
                    z=z,
                    nx=nx,
                    ny=ny,
                    nz=nz,
                    born=max(0.50, born),
                    kind=PINE,
                    glyph=ch,
                    ink=col,
                    phase=rng.uniform(0.0, math.tau),
                )
            )

        # ------------------------------------------------------------------
        # 4. CIRCULAR LUMINOUS ICY-BLUE SNOW FLOOR DISC (t = 3.25s .. 4.35s)
        # ------------------------------------------------------------------
        floor_pts = int(1450 * density_scale)
        for _ in range(floor_pts):
            rad_u = rng.random() ** 0.56
            r = rad_u * self.floor_radius
            theta = rng.uniform(0.0, math.tau)
            fx = math.cos(theta) * r
            fz = math.sin(theta) * r
            fy = rng.uniform(-0.008, 0.010)

            edge_fade = clamp((1.0 - rad_u * rad_u) ** 1.05, 0.10, 1.0)
            spark = rng.random()
            if spark > 0.84:
                ch = "*" if rad_u < 0.80 else "+"
                col = scale_rgb((232, 244, 255), 0.58 + 0.42 * edge_fade)
            elif spark > 0.44:
                ch = rng.choice([":", "+", "."])
                col = scale_rgb(
                    lerp_rgb((94, 144, 224), (186, 216, 252), rng.random()),
                    0.50 + 0.50 * edge_fade,
                )
            else:
                ch = "."
                col = scale_rgb(
                    lerp_rgb((56, 92, 166), (124, 168, 236), rng.random()),
                    0.42 + 0.58 * edge_fade,
                )

            born = 3.25 + rad_u * 0.95 + rng.uniform(0.0, 0.15)
            pts.append(
                Point3D(
                    x=fx,
                    y=fy,
                    z=fz,
                    nx=0.0,
                    ny=1.0,
                    nz=0.0,
                    born=born,
                    kind=FLOOR,
                    glyph=ch,
                    ink=col,
                    phase=rng.uniform(0.0, math.tau),
                )
            )

        if not decorate:
            return

        # ------------------------------------------------------------------
        # 5. SPIRALING CRIMSON RIBBON GARLAND (t = 4.10s .. 5.25s)
        # ------------------------------------------------------------------
        turns = 4.3
        ribbon_steps = int(210 * density_scale)
        for s in range(ribbon_steps):
            frac = s / max(1, ribbon_steps - 1)
            u = lerp(0.11, 0.92, frac)
            tier_f = u * num_tiers
            tier_idx = min(num_tiers - 1, int(tier_f))
            tier_pos = tier_f - tier_idx
            theta = frac * turns * math.tau + 0.45
            lobes = 6 + tier_idx // 2
            lobe_mod = 1.0 + 0.13 * math.cos(lobes * theta + tier_idx * 1.42)

            cone_r = (
                lerp(0.045, self.base_radius, u ** 0.94)
                * lerp(0.62, 1.12, tier_pos ** 0.72)
                * lobe_mod
            )
            r = cone_r + 0.024
            y_center = self.apex_y - u * self.tree_height - 0.02

            rx = math.cos(theta) * r
            rz = math.sin(theta) * r
            ch_r = "#" if s % 2 == 0 else "="
            col = (242, 38, 52) if s % 4 != 0 else (255, 92, 96)
            pts.append(
                Point3D(
                    x=rx,
                    y=y_center,
                    z=rz,
                    nx=math.cos(theta),
                    ny=0.22,
                    nz=math.sin(theta),
                    born=4.10 + frac * 1.15,
                    kind=GARLAND,
                    glyph=ch_r,
                    ink=col,
                    phase=frac * 8.0,
                )
            )

        # ------------------------------------------------------------------
        # 6. 3D GLASS ORNAMENTS & TWINKLING STRING LIGHTS (t = 4.45s .. 5.75s)
        # ------------------------------------------------------------------
        ornament_count = int(76 * density_scale)
        for k in range(ornament_count):
            u = lerp(0.12, 0.93, (k + 0.5) / ornament_count)
            theta = k * 2.399963229728653 + rng.uniform(-0.18, 0.18)
            tier_f = u * num_tiers
            tier_idx = min(num_tiers - 1, int(tier_f))
            tier_pos = tier_f - tier_idx
            lobes = 6 + tier_idx // 2
            lobe_mod = 1.0 + 0.14 * math.cos(lobes * theta + tier_idx * 1.42)

            r = (
                lerp(0.05, self.base_radius, u ** 0.94)
                * lerp(0.68, 1.12, tier_pos ** 0.72)
                * lobe_mod
                + 0.026
            )
            y = self.apex_y - u * self.tree_height - 0.022
            ox = math.cos(theta) * r
            oz = math.sin(theta) * r

            if k % 3 == 0:
                ch, col = rng.choice(GLASS_PALETTE)
                kind_o = GLASS
                born = 4.45 + u * 1.05 + rng.uniform(0.0, 0.20)
            else:
                ch = "*"
                col = BULB_PALETTE[k % len(BULB_PALETTE)]
                kind_o = BULB
                born = 4.65 + u * 1.05 + rng.uniform(0.0, 0.25)

            pts.append(
                Point3D(
                    x=ox,
                    y=y,
                    z=oz,
                    nx=math.cos(theta),
                    ny=0.25,
                    nz=math.sin(theta),
                    born=born,
                    kind=kind_o,
                    glyph=ch,
                    ink=col,
                    phase=rng.uniform(0.0, math.tau),
                )
            )

        # ------------------------------------------------------------------
        # 7. FOUR 3D WRAPPED GIFT BOXES SITTING CLEARLY ON THE SNOW DISC
        #    (Crimson+Gold hero box front-left, Sapphire+Gold front-right,
        #     Pearl+Red back-left, Holly Green+Red back-right)
        # ------------------------------------------------------------------
        gift_specs = [
            # (center_x, center_z, sx, sy, sz, yaw, box_rgb, ribbon_rgb, born_t)
            (-0.36, 0.56, 0.27, 0.23, 0.24, 0.34, (226, 36, 46), (255, 218, 76), 5.35),
            (0.48, 0.44, 0.19, 0.17, 0.18, -0.38, (54, 110, 238), (246, 220, 120), 5.60),
            (-0.56, -0.38, 0.20, 0.18, 0.19, 0.52, (222, 232, 244), (238, 44, 56), 5.82),
            (0.38, -0.54, 0.22, 0.19, 0.20, -0.26, (38, 152, 70), (244, 52, 62), 6.02),
        ]
        for gx, gz, sx, sy, sz, yaw, box_col, rib_col, born_base in gift_specs:
            self._add_gift_box(gx, gz, sx, sy, sz, yaw, box_col, rib_col, born_base, rng)

    def _add_gift_box(
        self,
        cx: float,
        cz: float,
        sx: float,
        sy: float,
        sz: float,
        yaw: float,
        box_col: RGB,
        rib_col: RGB,
        born_base: float,
        rng: random.Random,
    ) -> None:
        pts = self.points
        cos_y = math.cos(yaw)
        sin_y = math.sin(yaw)

        def to_world(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (
                cx + lx * cos_y - lz * sin_y,
                ly,
                cz + lx * sin_y + lz * cos_y,
            )

        def rot_n(nx: float, ny: float, nz: float) -> tuple[float, float, float]:
            return (nx * cos_y - nz * sin_y, ny, nx * sin_y + nz * cos_y)

        hx, hz = sx * 0.5, sz * 0.5
        rib_half = 0.028
        step = 0.022

        nx_steps = max(5, int(round(sx / step)))
        ny_steps = max(5, int(round(sy / step)))
        nz_steps = max(5, int(round(sz / step)))

        # Four vertical side faces
        side_faces = [
            # (axis, fixed_val, n_local, u_steps, u_half)
            ("z", hz, (0.0, 0.0, 1.0), nx_steps, hx),
            ("z", -hz, (0.0, 0.0, -1.0), nx_steps, hx),
            ("x", hx, (1.0, 0.0, 0.0), nz_steps, hz),
            ("x", -hx, (-1.0, 0.0, 0.0), nz_steps, hz),
        ]
        for axis, fixed, n_loc, u_steps, u_half in side_faces:
            wnx, wny, wnz = rot_n(*n_loc)
            for iy in range(ny_steps + 1):
                ly = (iy / ny_steps) * sy
                for iu in range(u_steps + 1):
                    lu = lerp(-u_half, u_half, iu / u_steps)
                    lx, lz = (lu, fixed) if axis == "z" else (fixed, lu)
                    wx, wy, wz = to_world(lx, ly, lz)
                    is_rib = abs(lu) <= rib_half or abs(ly - sy * 0.5) <= rib_half * 0.85
                    if is_rib:
                        ch = "|" if abs(lu) <= rib_half else "="
                        if abs(lu) <= rib_half and abs(ly - sy * 0.5) <= rib_half * 0.85:
                            ch = "+"
                        col = rib_col
                    else:
                        ch = "#" if (iu + iy) % 2 == 0 else "%"
                        col = box_col
                    pts.append(
                        Point3D(
                            x=wx,
                            y=wy,
                            z=wz,
                            nx=wnx,
                            ny=wny,
                            nz=wnz,
                            born=born_base + (iy / ny_steps) * 0.22,
                            kind=GIFT,
                            glyph=ch,
                            ink=col,
                            phase=rng.uniform(0.0, math.tau),
                        )
                    )

        # Top face (+Y) with crossed ribbon
        for ix in range(nx_steps + 1):
            lx = lerp(-hx, hx, ix / nx_steps)
            for iz in range(nz_steps + 1):
                lz = lerp(-hz, hz, iz / nz_steps)
                wx, wy, wz = to_world(lx, sy, lz)
                is_rib = abs(lx) <= rib_half or abs(lz) <= rib_half
                if is_rib:
                    ch = "+" if (abs(lx) <= rib_half and abs(lz) <= rib_half) else "="
                    col = rib_col
                else:
                    ch = "#" if (ix + iz) % 2 == 0 else "="
                    col = lerp_rgb(box_col, (255, 255, 255), 0.14)
                pts.append(
                    Point3D(
                        x=wx,
                        y=wy,
                        z=wz,
                        nx=0.0,
                        ny=1.0,
                        nz=0.0,
                        born=born_base + 0.24,
                        kind=GIFT,
                        glyph=ch,
                        ink=col,
                        phase=rng.uniform(0.0, math.tau),
                    )
                )

        # Ribbon bow sitting on top center of the gift box
        bow_offsets = [
            (0.0, 0.022, 0.0, "*"),
            (-0.032, 0.030, 0.0, "o"),
            (0.032, 0.030, 0.0, "o"),
            (0.0, 0.030, -0.030, "o"),
            (0.0, 0.030, 0.030, "o"),
        ]
        bright_rib = lerp_rgb(rib_col, (255, 255, 240), 0.35)
        for bx, by, bz, ch in bow_offsets:
            wx, wy, wz = to_world(bx, sy + by, bz)
            pts.append(
                Point3D(
                    x=wx,
                    y=wy,
                    z=wz,
                    nx=0.0,
                    ny=1.0,
                    nz=0.0,
                    born=born_base + 0.30,
                    kind=GIFT,
                    glyph=ch,
                    ink=bright_rib,
                    phase=rng.uniform(0.0, math.tau),
                )
            )

    def render(
        self,
        frame: Grid,
        t: float,
        show_lights: bool = True,
        show_ornaments: bool = True,
        show_garland_and_gifts: bool = True,
    ) -> None:
        """Project and shade all visible 3D particles onto frame with Z-buffering."""
        frame.clear()
        self.snow.fill(frame, t)

        angle = (t * 0.28) if self.spin else 0.12
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        cos_p = self.cos_p
        sin_p = self.sin_p
        cam_dist = self.cam_dist
        look_y = self.look_y
        scale_x = self.scale_x
        scale_y = self.scale_y
        cx = self.cx
        cy = self.cy

        # Key light direction in view space (upper front-left)
        lx, ly, lz = -0.38, 0.56, 0.74

        put_z = frame.put_z
        w = frame.width
        h = frame.height

        for p in self.points:
            if p.born > t:
                continue
            kind = p.kind
            if kind == BULB and not show_lights:
                continue
            if kind == GLASS and not show_ornaments:
                continue
            if (kind == GARLAND or kind == GIFT) and not show_garland_and_gifts:
                continue

            age = t - p.born

            if p.billboard:
                # Star stays centered over the apex and faces the camera cleanly
                rx = p.x
                ry = p.y - look_y
                rz = 0.08
                rnx, rny, rnz = 0.0, 0.0, 1.0
            else:
                rx = p.x * cos_a - p.z * sin_a
                rz = p.x * sin_a + p.z * cos_a
                ry = p.y - look_y
                rnx = p.nx * cos_a - p.nz * sin_a
                rnz = p.nx * sin_a + p.nz * cos_a
                rny = p.ny

            # Camera pitch transform
            vy = ry * cos_p - rz * sin_p
            vz = ry * sin_p + rz * cos_p

            depth = cam_dist - vz
            if depth <= 0.4:
                continue
            inv_d = cam_dist / depth

            sx = int(round(cx + rx * inv_d * scale_x))
            sy = int(round(cy - vy * inv_d * scale_y))
            if not (0 <= sx < w and 0 <= sy < h):
                continue

            # Z-key: larger vz is closer to camera; bias bulbs/ornaments/star slightly forward
            z_key = vz
            ch = p.glyph
            col = p.ink

            if kind == FLOOR:
                fade_in = min(1.0, age / 0.40)
                tw = 0.74 + 0.26 * math.sin(t * 2.4 + p.phase)
                # Subtle front-to-back depth attenuation on the snow disc
                depth_dim = clamp(0.68 + 0.36 * (vz + 0.6), 0.38, 1.15)
                col = scale_rgb(col, fade_in * tw * depth_dim)
                z_key -= 0.06

            elif kind == PINE:
                ndotl = clamp(rnx * lx + rny * ly + rnz * lz, 0.0, 1.0)
                depth_shade = clamp(0.46 + 0.54 * ((vz + 0.85) / 1.7), 0.34, 1.12)
                shade = (0.48 + 0.62 * ndotl) * depth_shade
                if age < 0.32:
                    flash = 1.0 - age / 0.32
                    if age < 0.08:
                        ch = "*" if p.phase > 3.1 else "+"
                    col = lerp_rgb(scale_rgb(col, shade), (220, 252, 232), flash * 0.75)
                else:
                    col = scale_rgb(col, shade)

            elif kind == TRUNK:
                ndotl = clamp(rnx * lx + rny * ly + rnz * lz, 0.0, 1.0)
                col = scale_rgb(col, 0.45 + 0.65 * ndotl)

            elif kind == GARLAND:
                ndotl = clamp(rnx * lx + rny * ly + rnz * lz, 0.0, 1.0)
                depth_shade = clamp(0.55 + 0.50 * ((vz + 0.8) / 1.6), 0.38, 1.12)
                shade = (0.52 + 0.58 * ndotl) * depth_shade
                if age < 0.25:
                    col = lerp_rgb(scale_rgb(col, shade), (255, 195, 195), (1.0 - age / 0.25) * 0.7)
                else:
                    col = scale_rgb(col, shade)
                z_key += 0.045

            elif kind == GIFT:
                ndotl = clamp(rnx * lx + rny * ly + rnz * lz, 0.0, 1.0)
                shade = 0.46 + 0.66 * ndotl
                if age < 0.28:
                    col = lerp_rgb(scale_rgb(col, shade), (255, 250, 225), (1.0 - age / 0.28) * 0.65)
                else:
                    col = scale_rgb(col, shade)
                z_key += 0.02

            elif kind == GLASS:
                ndotl = clamp(rnx * lx + rny * ly + rnz * lz, 0.0, 1.0)
                shade = 0.58 + 0.52 * ndotl
                col = scale_rgb(col, shade)
                if age < 0.28:
                    col = lerp_rgb(col, (255, 255, 255), (1.0 - age / 0.28) * 0.85)
                else:
                    glint = math.sin(t * 2.4 + p.phase) ** 14
                    if glint > 0.76:
                        col = lerp_rgb(col, (255, 255, 255), (glint - 0.76) * 3.2)
                z_key += 0.055

            elif kind == BULB:
                fade_in = min(1.0, age / 0.28)
                wave = 0.5 + 0.5 * math.sin(t * 4.0 + p.phase)
                brightness = fade_in * (0.60 + 0.40 * wave)
                if brightness > 0.84:
                    ch = "*"
                    col = lerp_rgb(col, (255, 255, 248), (brightness - 0.84) * 3.8)
                elif brightness > 0.68:
                    ch = "+"
                    col = scale_rgb(col, brightness)
                else:
                    ch = "o"
                    col = scale_rgb(col, brightness)
                z_key += 0.065

            elif kind == STAR:
                fade_in = min(1.0, age / 0.35)
                pulse = 0.78 + 0.22 * math.sin(t * 4.2 - p.phase * 0.7)
                col = scale_rgb(col, fade_in * pulse)
                z_key += 0.12

            put_z(sx, sy, z_key, ch, col)

        # Swirling upward magic sparkle particles (prominent during build, gentle afterward)
        if show_lights and 0.4 <= t:
            spark_fade = 1.0 if t < 6.2 else clamp(1.0 - (t - 6.2) / 3.0, 0.22, 1.0)
            for s_ang, s_u0, s_spd, s_ph, s_col in self.swirl_sparks:
                su = (s_u0 + t * s_spd) % 1.0  # 0 at base -> 1 at apex
                r_swirl = lerp(self.base_radius * 1.08, 0.10, su)
                ang_sw = s_ang + t * 1.45 + su * 5.2
                sx3 = math.cos(ang_sw) * r_swirl
                sz3 = math.sin(ang_sw) * r_swirl
                sy3 = self.base_y + su * self.tree_height - look_y

                vy = sy3 * cos_p - sz3 * sin_p
                vz = sy3 * sin_p + sz3 * cos_p
                depth = cam_dist - vz
                if depth <= 0.4:
                    continue
                inv_d = cam_dist / depth
                px = int(round(cx + sx3 * inv_d * scale_x))
                py = int(round(cy - vy * inv_d * scale_y))
                tw = (0.45 + 0.55 * math.sin(t * 5.5 + s_ph)) * spark_fade
                if tw > 0.30:
                    ch_s = "*" if tw > 0.72 else ("+" if tw > 0.48 else ".")
                    put_z(px, py, vz + 0.09, ch_s, scale_rgb(s_col, tw))

        # Sparse foreground snowflakes drifting in front of everything
        self.snow.fill_foreground(frame, t)


# ==============================================================================
# TERMINAL RUNTIME & CLI
# ==============================================================================


class TerminalSession:
    """Manages alternate screen, hidden cursor, and non-blocking single-key input."""

    def __init__(self, interactive: bool = True) -> None:
        self.interactive = interactive and sys.stdin.isatty() and termios is not None
        self._old_settings = None

    def __enter__(self) -> "TerminalSession":
        if self.interactive and termios is not None and tty is not None:
            self._old_settings = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        sys.stdout.write("\033[?1049h\033[?25l\033[2J\033[H")
        sys.stdout.flush()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._old_settings is not None and termios is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_settings)
        sys.stdout.write("\033[0m\033[?25h\033[?1049l")
        sys.stdout.flush()

    def poll_key(self) -> Optional[str]:
        if not self.interactive:
            return None
        ready, _, _ = select.select([sys.stdin], [], [], 0)
        if ready:
            return os.read(sys.stdin.fileno(), 1).decode("utf-8", errors="ignore")
        return None


def resolve_dimensions(
    req_width: Optional[int], req_height: Optional[int]
) -> tuple[int, int]:
    term = shutil.get_terminal_size(fallback=(96, 46))
    w = req_width if req_width is not None else min(120, max(44, term.columns))
    h = req_height if req_height is not None else min(56, max(22, term.lines - 1))
    return w, h


def build_classic_scene(
    width: int, height: int, seed: int, decorate: bool
) -> tuple[Grid, Snow, Tree]:
    rng = random.Random(seed)
    tree = Tree.generate(width, height, rng, decorate=decorate)
    snow = Snow(width, height, tree.horizon_y, rng, draw_horizon_ground=True)
    frame = Grid(width, height)
    return frame, snow, tree


def build_3d_scene(
    width: int, height: int, seed: int, decorate: bool, spin: bool
) -> tuple[Grid, Scene3D]:
    rng = random.Random(seed)
    scene = Scene3D(width, height, rng, decorate=decorate, spin=spin)
    frame = Grid(width, height)
    return frame, scene


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Animated ASCII Christmas tree builder for the terminal."
    )
    parser.add_argument(
        "--style",
        choices=("3d", "classic"),
        default="3d",
        help="Visual style: '3d' (rotating tiered frosted tree, snow disc & presents) or 'classic' (horizon plane pine tree). Default: 3d",
    )
    parser.add_argument("--width", type=int, default=None, help="Canvas width in columns")
    parser.add_argument("--height", type=int, default=None, help="Canvas height in rows")
    parser.add_argument("--fps", type=float, default=24.0, help="Frames per second (default: 24)")
    parser.add_argument(
        "--speed", type=float, default=1.0, help="Animation speed multiplier (default: 1.0)"
    )
    parser.add_argument(
        "--no-spin",
        action="store_true",
        help="Disable slow 3D rotation in 3D style",
    )
    parser.add_argument(
        "--no-decorations",
        "--plain",
        dest="no_decorations",
        action="store_true",
        help="Build only the bare pine tree, trunk, snow, and ground",
    )
    parser.add_argument(
        "--static",
        action="store_true",
        help="Render a single frame to stdout and exit",
    )
    parser.add_argument(
        "--time",
        type=float,
        default=10.0,
        help="Animation timestamp in seconds when using --static (default: 10.0)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional random seed for reproducible tree layout",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Optional duration in seconds before exiting automatically",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    seed = args.seed if args.seed is not None else random.randrange(1_000_000)
    width, height = resolve_dimensions(args.width, args.height)
    decorate = not args.no_decorations
    style = args.style
    spin = not args.no_spin

    frame_3d, scene_3d = build_3d_scene(width, height, seed, decorate=decorate, spin=spin)
    frame_cl, snow_cl, tree_cl = build_classic_scene(width, height, seed, decorate=decorate)

    if args.static:
        if style == "3d":
            scene_3d.render(
                frame_3d,
                args.time,
                show_lights=decorate,
                show_ornaments=decorate,
                show_garland_and_gifts=decorate,
            )
            sys.stdout.write(frame_3d.to_ansi(origin_move=False) + "\n")
        else:
            render_frame(
                frame_cl, snow_cl, tree_cl, args.time, show_lights=decorate, show_ornaments=decorate
            )
            sys.stdout.write(frame_cl.to_ansi(origin_move=False) + "\n")
        sys.stdout.flush()
        return 0

    resized = False

    def _on_resize(signum, _frame) -> None:
        nonlocal resized
        resized = True

    if hasattr(signal, "SIGWINCH"):
        signal.signal(signal.SIGWINCH, _on_resize)

    fps = max(1.0, args.fps)
    frame_dt = 1.0 / fps
    speed = max(0.05, args.speed)
    show_lights = decorate
    show_ornaments = decorate
    show_garland = decorate
    paused = False
    sim_t = 0.0
    last_wall = time.monotonic()
    elapsed_wall = 0.0

    try:
        with TerminalSession(interactive=True) as session:
            while True:
                now = time.monotonic()
                dt = now - last_wall
                last_wall = now
                elapsed_wall += dt

                if args.duration is not None and elapsed_wall >= args.duration:
                    break

                if resized and args.width is None and args.height is None:
                    resized = False
                    new_w, new_h = resolve_dimensions(args.width, args.height)
                    if (new_w, new_h) != (width, height):
                        width, height = new_w, new_h
                        frame_3d, scene_3d = build_3d_scene(
                            width, height, seed, decorate=decorate, spin=spin
                        )
                        frame_cl, snow_cl, tree_cl = build_classic_scene(
                            width, height, seed, decorate=decorate
                        )
                        sys.stdout.write("\033[2J\033[H")

                key = session.poll_key()
                if key:
                    low = key.lower()
                    if low == "q" or key == "\x1b" or key == "\x03":
                        break
                    elif low == "r":
                        sim_t = 0.0
                    elif low == "m":
                        style = "classic" if style == "3d" else "3d"
                        sim_t = 0.0
                    elif low == "p":
                        spin = not spin
                        scene_3d.spin = spin
                    elif low == "g":
                        show_garland = not show_garland
                    elif low == "l":
                        show_lights = not show_lights
                    elif low == "o":
                        show_ornaments = not show_ornaments
                    elif low == "s":
                        scene_3d.snow.enabled = not scene_3d.snow.enabled
                        snow_cl.enabled = not snow_cl.enabled
                    elif key == " ":
                        paused = not paused

                if not paused:
                    sim_t += dt * speed

                if style == "3d":
                    scene_3d.render(
                        frame_3d,
                        sim_t,
                        show_lights=show_lights,
                        show_ornaments=show_ornaments,
                        show_garland_and_gifts=show_garland,
                    )
                    ansi = frame_3d.to_ansi(origin_move=True)
                else:
                    render_frame(
                        frame_cl,
                        snow_cl,
                        tree_cl,
                        sim_t,
                        show_lights=show_lights,
                        show_ornaments=show_ornaments,
                    )
                    ansi = frame_cl.to_ansi(origin_move=True)

                sys.stdout.write("\033[?2026h" + ansi + "\033[?2026l")
                sys.stdout.flush()

                sleep_time = frame_dt - (time.monotonic() - now)
                if sleep_time > 0:
                    time.sleep(sleep_time)
    except KeyboardInterrupt:
        pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
