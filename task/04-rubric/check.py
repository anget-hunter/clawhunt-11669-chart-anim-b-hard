# -*- coding: utf-8 -*-
"""11669「青苇洲市共享单车月度骑行量」判定脚本。

    python 04-rubric/check.py          # 在 task/ 目录里
    python task/04-rubric/check.py     # 在仓库根目录里

退出码：0 全部通过；1 有判据不通过；2 缺依赖或页面打不开（打印 SKIP）。
可选参数：
    --shots 目录       保存关键状态截图（两个视口各 4 张）
    --siblings 目录    跨单比对：核对同批其他单 02-inputs 的列名与数值（同题五单按任务说明不打开）
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = TASK_DIR.parent
REF_DIR = TASK_DIR / "03-reference"
BRIEF = TASK_DIR / "01-brief" / "需求原文.md"
RUBRIC = TASK_DIR / "04-rubric" / "rubric.md"
LICENSES = TASK_DIR / "05-licenses" / "来源与授权.md"
CSV_PATH = TASK_DIR / "02-inputs" / "bike_monthly.csv"
SVG_REF = TASK_DIR / "02-inputs" / "参考图-终态.svg"
RIDES_JS = REF_DIR / "src" / "rides.js"

VIEWPORTS = [(1024, 768), (1440, 900)]
EDGE_PAD = 14.0
OVERLAP_MAX = 0.32
LUMA_STD_MIN = 4.5
BLUE_SHARE_MAX = 0.12
GLYPH_MIN = 0.98
EASE_MS = (120, 280)
TICK_MS = 900
SPEEDS = (1, 2, 4)
FRAME_MS = 75
GATE_FAST_MIN = 0.06
GATE_STILL_MAX_1X = 0.90
GATE_STILL_MAX_4X = 0.60
PX_TOL = 1.0
THUMB = 18.0
CLOCK_T0 = "2026-01-01T00:00:00Z"
CLOCK_T1 = "2026-01-01T00:00:01Z"

CONTRACT_FILES = [
    "01-brief/需求原文.md",
    "02-inputs/bike_monthly.csv",
    "02-inputs/参考图-终态.svg",
    "03-reference/index.html",
    "03-reference/src/rides.js",
    "03-reference/src/line.js",
    "03-reference/src/race.js",
    "03-reference/src/timeline.js",
    "03-reference/assets/theme.css",
    "03-reference/README.md",
    "04-rubric/rubric.md",
    "04-rubric/check.py",
    "05-licenses/来源与授权.md",
    "tools/gen_data.py",
]

SKIP_DIRS = {".git", "__pycache__", ".idea", ".vscode", ".DS_Store"}
CONTRACT_SET = set(CONTRACT_FILES) | {".gitattributes"}
# 同题（11667）与同题型（11629/11622/11623/11624）的单按任务说明不打开，不参与跨单比对
EXCLUDE_SIBLINGS = ("p11667-", "p11629-", "p11622-", "p11623-", "p11624-")
SELF_TAG = "p11669"                      # 跨单比对时按单号认出自己，不按路径

GROUPS = {"视觉": ("V", 4), "功能": ("F", 6), "定量": ("Q", 4)}


class Skip(Exception):
    """缺依赖或页面打不开：打印 SKIP，退出码 2。"""


class Result:
    def __init__(self, cid: str, title: str):
        self.id = cid
        self.title = title
        self.measured: list[str] = []
        self.problems: list[str] = []

    @property
    def ok(self) -> bool:
        return not self.problems

    def add(self, text: str) -> None:
        self.measured.append(text)

    def need(self, cond: bool, problem: str) -> bool:
        if not cond:
            self.problems.append(problem)
        return bool(cond)


# --------------------------------------------------------------------------- 数据

class Data:
    def __init__(self) -> None:
        with CSV_PATH.open(encoding="utf-8", newline="") as f:
            rd = csv.reader(f)
            self.header = next(rd)
            self.rows = [tuple(r) for r in rd]
        self.months: list[str] = []
        self.districts: list[str] = []
        self.rides: dict[str, list[int]] = {}
        for month, district, value in self.rows:
            if month not in self.months:
                self.months.append(month)
            if district not in self.districts:
                self.districts.append(district)
                self.rides[district] = []
            self.rides[district].append(int(value))
        self.totals = [sum(self.rides[d][i] for d in self.districts) for i in range(len(self.months))]

    def series(self, key: str) -> list[int]:
        return self.totals if key == "all" else self.rides[key]

    def rank(self, month: int) -> dict[str, int]:
        """名次：按 rides 降序，并列按 CSV 里的区域顺序。"""
        vals = {d: self.rides[d][month - 1] for d in self.districts}
        order = sorted(self.districts, key=lambda d: (-vals[d], self.districts.index(d)))
        return {d: order.index(d) + 1 for d in self.districts}


def fmt_int(n: int) -> str:
    return f"{n:,}"


def fmt_yoy(cur: int, prev: int) -> str:
    t = math.floor((cur / prev - 1) * 1000 + 0.5)
    sign = "-" if t < 0 else "+"
    t = abs(t)
    return f"{sign}{t // 10}.{t % 10}%"


def nice_scale(max_value: int) -> tuple[int, int]:
    """纵轴刻度步长与上限：与 src/line.js 同一算法，这里按 CSV 独立重算，不读页面的刻度。"""
    top = max_value / 10000 * 1.06
    raw = top / 5
    mag = 10 ** math.floor(math.log10(raw))
    step = next((c * mag for c in (1, 1.5, 2, 2.5, 3, 4, 5, 7.5) if c * mag >= raw), 7.5 * mag)
    return round(step * 10000), round(step * math.ceil(top / step) * 10000)


def fmt_tick(v: int) -> str:
    if v == 0:
        return "0"
    wan = v / 10000
    return f"{wan:.0f}万" if abs(wan - round(wan)) < 1e-9 else f"{wan:.1f}万"


def parse_rides_js(text: str) -> tuple[list[str], list[str], dict[str, list[int]]]:
    months = re.search(r"months:\s*\[(.*?)\]", text, re.S)
    districts = re.search(r"districts:\s*\[(.*?)\]", text, re.S)
    rides_part = text[text.index("rides:"):]
    rides = {k: [int(x) for x in v.split(",") if x.strip()] for k, v in re.findall(r'"([^"]+)":\s*\[([^\]]*)\]', rides_part)}
    return (
        re.findall(r'"([^"]+)"', months.group(1)) if months else [],
        re.findall(r'"([^"]+)"', districts.group(1)) if districts else [],
        rides,
    )


# --------------------------------------------------------------------------- 需求原文里的版式规范

def parse_spec() -> dict:
    spec: dict = {"size": {}, "line": {}, "space": {}, "radius": {}, "accent": None, "ease": None}
    section = ""
    for raw in BRIEF.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("### "):
            section = line[4:]
            continue
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2 or set(cells[0]) <= set("-: "):
            continue
        px = lambda c: bool(re.match(r"^\d+(\.\d+)?px$", c))
        if section == "字号层级" and len(cells) == 4 and px(cells[1]) and px(cells[2]) and cells[3].isdigit():
            spec["size"][cells[0]] = (float(cells[1].rstrip("px")), float(cells[2].rstrip("px")), int(cells[3]))
        elif section == "关键线条" and len(cells) == 2 and px(cells[1]):
            spec["line"][cells[0]] = float(cells[1].rstrip("px"))
        elif section == "间距" and len(cells) == 2 and px(cells[1]):
            spec["space"][cells[0]] = float(cells[1].rstrip("px"))
        elif section == "圆角" and len(cells) == 2 and (px(cells[1]) or cells[1].endswith("%")):
            spec["radius"][cells[0]] = float(cells[1].rstrip("px")) if px(cells[1]) else cells[1]
    text = BRIEF.read_text(encoding="utf-8")
    m = re.search(r"强调色 `#([0-9A-Fa-f]{6})`", text)
    if m:
        spec["accent"] = m.group(1).upper()
    m = re.search(r"缓动曲线：`([^`]+)`", text)
    if m:
        spec["ease"] = m.group(1)
    m = re.search(r"每个月停 (\d+) 毫秒", text)
    if m:
        spec["tick_ms"] = int(m.group(1))
    m = re.search(r"其中过渡约 (\d+) 毫秒", text)
    if m:
        spec["tween_ms"] = int(m.group(1))
    m = re.search(r"依次延后 ([\d、]+) 毫秒", text)
    if m:
        spec["stagger"] = [int(x) for x in m.group(1).split("、")]
    return spec


def parse_rubric() -> tuple[dict[str, list[dict]], dict[str, list[str]]]:
    """返回 ({组名: [判据]}, {R 编号: [判据编号]})。"""
    groups: dict[str, list[dict]] = {g: [] for g in GROUPS}
    mapping: dict[str, list[str]] = {}
    group = ""
    item: dict | None = None
    in_map = False
    for raw in RUBRIC.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("## "):
            group = next((g for g in GROUPS if line[3:].startswith(g)), "")
            item = None
            in_map = line[3:].startswith("需求条目与判据对照")
            continue
        if in_map and line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) == 2 and re.match(r"^R\d+\b", cells[0]):
                mapping[re.match(r"^(R\d+)", cells[0]).group(1)] = [c.strip(" `") for c in cells[1].split("、")]
            continue
        if group and line.startswith("### "):
            head = line[4:].split(None, 1)
            item = {"id": head[0], "title": head[1] if len(head) > 1 else "", "判定办法": "", "达标线": "", "断言": "", "对应需求": ""}
            groups[group].append(item)
            continue
        if item is not None and line.startswith("- ") and "：" in line:
            key, _, value = line[2:].partition("：")
            if key in item:
                item[key] = value.strip()
    return groups, mapping


# --------------------------------------------------------------------------- PNG 解码与像素统计（标准库）

def decode_png(data: bytes) -> tuple[int, int, int, bytearray]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise Skip("截图不是 PNG")
    pos, idat, w, h, depth, ctype = 8, bytearray(), 0, 0, 0, 0
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or interlace:
                raise Skip(f"不支持的 PNG 格式（位深 {depth}，颜色类型 {ctype}）")
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + length
    raw = zlib.decompress(bytes(idat))
    bpp = 4 if ctype == 6 else 3
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytes(stride)
    p = 0
    for y in range(h):
        ft = raw[p]
        p += 1
        line = raw[p:p + stride]
        p += stride
        if ft == 0:
            cur = bytearray(line)
        elif ft == 1:
            cur = bytearray(line)
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 2:
            m7 = int.from_bytes(b"\x7f" * stride, "big")
            m8 = int.from_bytes(b"\x80" * stride, "big")
            a = int.from_bytes(line, "big")
            b = int.from_bytes(prev, "big")
            cur = bytearray((((a & m7) + (b & m7)) ^ ((a ^ b) & m8)).to_bytes(stride, "big"))
        elif ft == 3:
            cur = bytearray(line)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            cur = bytearray(line)
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        else:
            raise Skip(f"未知的 PNG 行滤波器 {ft}")
        out[y * stride:(y + 1) * stride] = cur
        prev = cur
    return w, h, bpp, out


class Shot:
    def __init__(self, data: bytes):
        self.w, self.h, self.bpp, self.pix = decode_png(data)
        self.stride = self.w * self.bpp

    def luma_full(self) -> tuple[float, float]:
        """整幅截图的亮度均值与标准差。"""
        n = self.w * self.h
        r = self.pix[0::self.bpp]
        g = self.pix[1::self.bpp]
        b = self.pix[2::self.bpp]
        ys = [0.299 * x + 0.587 * y + 0.114 * z for x, y, z in zip(r, g, b)]
        mean = sum(ys) / n
        return mean, math.sqrt(max(0.0, sum((y - mean) ** 2 for y in ys) / n))

    def downscale(self, tw: int = 320) -> list[tuple[float, float, float]]:
        """缩到 tw 宽（面积平均），返回 RGB 列表。"""
        w, h, bpp, pix, stride = self.w, self.h, self.bpp, self.pix, self.stride
        th = max(1, round(h * tw / w))
        xs = [(int(i * w / tw), max(int(i * w / tw) + 1, int((i + 1) * w / tw))) for i in range(tw)]
        ys = [(int(j * h / th), max(int(j * h / th) + 1, int((j + 1) * h / th))) for j in range(th)]
        out: list[tuple[float, float, float]] = []
        for y0, y1 in ys:
            rows = [pix[y * stride:(y + 1) * stride] for y in range(y0, y1)]
            for x0, x1 in xs:
                a, b = x0 * bpp, x1 * bpp
                r = g = bl = 0
                for row in rows:
                    seg = row[a:b]
                    r += sum(seg[0::bpp])
                    g += sum(seg[1::bpp])
                    bl += sum(seg[2::bpp])
                cnt = (y1 - y0) * (x1 - x0)
                out.append((r / cnt, g / cnt, bl / cnt))
        return out

    def blue_purple_share(self) -> float:
        total = 0
        for r, g, b in self.downscale(320):
            mx, mn = max(r, g, b), min(r, g, b)
            if mx <= 0:
                continue
            sat = (mx - mn) / mx
            if sat < 0.30 or mx < 0.06 * 255 or mx > 0.90 * 255:
                continue
            d = mx - mn
            if d == 0:
                continue
            if mx == r:
                hue = (60 * ((g - b) / d)) % 360
            elif mx == g:
                hue = 60 * ((b - r) / d) + 120
            else:
                hue = 60 * ((r - g) / d) + 240
            if 225 <= hue < 300:
                total += 1
        return total / (320 * max(1, round(self.h * 320 / self.w)))

    def ink_rows(self, box: tuple[float, float, float, float], bg: tuple[float, float, float], fg: tuple[float, float, float]) -> int:
        """文字框内的墨迹高度（像素行数）：与背景色差达到文字/背景色差的 25% 即算墨迹。"""
        x0 = max(0, int(math.floor(box[0])))
        y0 = max(0, int(math.floor(box[1])))
        x1 = min(self.w, int(math.ceil(box[2])))
        y1 = min(self.h, int(math.ceil(box[3])))
        if x1 <= x0 or y1 <= y0:
            return 0
        thr = 0.25 * max(abs(fg[i] - bg[i]) for i in range(3))
        first = last = -1
        for y in range(y0, y1):
            base = y * self.stride
            for x in range(x0, x1):
                i = base + x * self.bpp
                if max(abs(self.pix[i] - bg[0]), abs(self.pix[i + 1] - bg[1]), abs(self.pix[i + 2] - bg[2])) >= thr:
                    if first < 0:
                        first = y
                    last = y
                    break
        return last - first + 1 if first >= 0 else 0

    def dark_pixels(self, box: tuple[float, float, float, float], limit: float = 110.0) -> int:
        x0, y0 = max(0, int(math.floor(box[0]))), max(0, int(math.floor(box[1])))
        x1, y1 = min(self.w, int(math.ceil(box[2]))), min(self.h, int(math.ceil(box[3])))
        n = 0
        for y in range(y0, y1):
            base = y * self.stride
            for x in range(x0, x1):
                i = base + x * self.bpp
                if 0.299 * self.pix[i] + 0.587 * self.pix[i + 1] + 0.114 * self.pix[i + 2] < limit:
                    n += 1
        return n


def contrast(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    l1 = 0.2126 * lin(fg[0]) + 0.7152 * lin(fg[1]) + 0.0722 * lin(fg[2])
    l2 = 0.2126 * lin(bg[0]) + 0.7152 * lin(bg[1]) + 0.0722 * lin(bg[2])
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# --------------------------------------------------------------------------- 页内脚本

STATE_JS = """() => {
  const q = (s) => document.querySelector(s), qa = (s) => [...document.querySelectorAll(s)];
  const box = (el) => { const b = el.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height }; };
  const r1 = (v) => Math.round(v * 100) / 100;
  const dots = qa('#line .pt__dot').map((d) => {
    const b = d.getBoundingClientRect();
    return { m: +d.parentNode.dataset.month, r: +d.getAttribute('r'), w: b.width, cx: b.left + b.width / 2, cy: b.top + b.height / 2,
             cur: d.parentNode.classList.contains('is-current'), fill: getComputedStyle(d).fill };
  }).filter((d) => d.w > 0);
  const rows = qa('#race .row').map((g) => ({
    key: g.dataset.district, cls: g.getAttribute('class'),
    bar: box(g.querySelector('.row__bar')), lane: box(g.querySelector('.row__lane')),
    rank: g.querySelector('.row__rank').textContent, value: g.querySelector('.row__value').textContent,
    barFill: getComputedStyle(g.querySelector('.row__bar')).fill,
    nameFill: getComputedStyle(g.querySelector('.row__name')).fill
  }));
  const grid = qa('#line .layer-grid line').map((l) => {
    const b = l.getBoundingClientRect();
    return { v: +l.dataset.value, cls: l.getAttribute('class'), x0: b.left, x1: b.right, y: b.top + b.height / 2, sw: getComputedStyle(l).strokeWidth };
  });
  const anims = document.getAnimations().map((a) => {
    const t = a.effect.getTiming();
    const props = a.effect.getKeyframes ? a.effect.getKeyframes().map((k) => Object.keys(k).filter((p) => !['offset', 'computedOffset', 'easing', 'composite'].includes(p)).join('+')) : [];
    const tg = a.effect.target;
    const cls = tg ? (tg.id || tg.getAttribute('class') || tg.tagName) : '';
    const ds = tg && tg.closest ? tg.closest('[data-district]') : null;
    return { kind: a.constructor.name, state: a.playState, dur: t.duration, delay: t.delay || 0, easing: t.easing, props,
             target: ds ? cls + ':' + ds.dataset.district : cls };
  });
  return {
    inner: [innerWidth, innerHeight], scrollW: document.documentElement.scrollWidth, scrollH: document.documentElement.scrollHeight,
    btn: q('#btn-play').textContent, prog: +q('#progress').value, valuetext: q('#progress').getAttribute('aria-valuetext'),
    fill: box(q('#progress-fill')),
    speed: qa('#speed button').map((b) => [b.dataset.speed, b.getAttribute('aria-checked')]),
    district: q('#district').value,
    readout: { month: q('#rd-month').textContent, scope: q('#rd-scope').textContent, total: q('#rd-total').textContent, yoy: q('#rd-yoy').textContent },
    notes: { race: q('#race-note').textContent, line: q('#line-note').textContent },
    dots, cursor: box(q('#line .cursor')),
    line: { stroke: getComputedStyle(q('#line .line')).stroke, cls: q('#line .line-layer').getAttribute('class') },
    grid, ytick: qa('#line .ytick').map((t) => t.textContent),
    rows,
    tips: qa('.tip').map((t) => ({ host: t.parentNode.id, on: t.classList.contains('is-on'), op: +getComputedStyle(t).opacity,
                                   text: t.innerText.replace(/\\s+/g, ' ').trim(), box: box(t) })),
    boxes: { controls: box(q('.controls')), race: box(q('#panel-race')), line: box(q('#panel-line')),
             raceSvg: box(q('#race svg')), lineSvg: box(q('#line svg')) },
    forbidden: qa('canvas, img, video, iframe, object, embed').length,
    svgCount: qa('svg').length,
    scripts: [...document.scripts].map((s) => s.getAttribute('src')),
    anims
  };
}"""

TEXT_BOXES_JS = """() => {
  const parseColor = (s) => {
    if (!s || s === 'none' || s === 'transparent') return null;
    const m = s.match(/^rgba?\\(\\s*([\\d.]+)[,\\s]+([\\d.]+)[,\\s]+([\\d.]+)(?:[,/\\s]+([\\d.]+))?\\s*\\)$/);
    if (!m) return null;
    return [Math.round(+m[1]), Math.round(+m[2]), Math.round(+m[3]), m[4] === undefined ? 1 : +m[4]];
  };
  const over = (c, bg) => { const a = c[3]; return [c[0] * a + bg[0] * (1 - a), c[1] * a + bg[1] * (1 - a), c[2] * a + bg[2] * (1 - a)]; };
  const SHAPES = ['rect', 'circle', 'ellipse', 'path', 'polygon', 'polyline', 'text', 'image', 'use'];
  const fillOf = (el) => {
    const cs = getComputedStyle(el), c = parseColor(cs.fill), o = parseFloat(cs.fillOpacity);
    return (!c || c[3] <= 0 || o <= 0) ? null : [c[0], c[1], c[2], c[3] * o];
  };
  const bgOf = (el, cx, cy) => {
    const chain = [];
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) chain.push(p);
    const html = [];
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) {
      const c = parseColor(getComputedStyle(p).backgroundColor);
      if (c && c[3] > 0) html.push(c);
    }
    // SVG 里先于文字绘制、几何上盖住文字中心的形状，也是这段文字的背景
    const shapes = [];
    for (let k = chain.length - 1; k >= 0; k--) {
      const p = chain[k];
      if (!(p instanceof SVGElement)) continue;
      const kids = [...p.children];
      const upto = k === 0 ? kids.length : kids.indexOf(chain[k - 1]);
      for (let j = 0; j < upto; j++) {
        const c = kids[j];
        if (!SHAPES.includes(c.tagName)) continue;
        const f = fillOf(c);
        if (!f) continue;
        const r = c.getBoundingClientRect();
        if (r.left <= cx && cx <= r.right && r.top <= cy && cy <= r.bottom) shapes.push(f);
      }
    }
    const layers = html.reverse().concat(shapes);
    let out = [255, 255, 255];
    for (let i = 0; i < layers.length; i++) out = over(layers[i], out);
    return out;
  };
  const ids = new WeakMap(); let nextId = 1;
  const idOf = (el) => { let v = ids.get(el); if (!v) { v = nextId++; ids.set(el, v); } return v; };
  const out = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walk.nextNode())) {
    const raw = n.nodeValue;
    if (!raw || !raw.trim()) continue;
    const el = n.parentElement;
    if (!el) continue;
    let texture = false, op = 1, vis = true;
    const chain = [];
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) {
      if (p.getAttribute('aria-hidden') === 'true' || p.hasAttribute('data-bleed')) { texture = true; break; }
      const cs = getComputedStyle(p);
      if (cs.display === 'none' || cs.visibility !== 'visible') { vis = false; break; }
      op *= parseFloat(cs.opacity);
      chain.push(idOf(p));
    }
    if (texture) { out.push({ texture: true, text: raw.trim().slice(0, 24) }); continue; }
    if (!vis || op < 0.55) continue;
    const isSvg = el instanceof SVGElement;
    const cs = getComputedStyle(el);
    let box;
    if (isSvg) {
      const r = el.getBoundingClientRect();
      box = { x0: r.left, y0: r.top, x1: r.right, y1: r.bottom };
    } else {
      const rg = document.createRange(); rg.selectNodeContents(n);
      const rects = [...rg.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
      if (!rects.length) continue;
      box = { x0: Math.min(...rects.map((r) => r.left)), y0: Math.min(...rects.map((r) => r.top)),
              x1: Math.max(...rects.map((r) => r.right)), y1: Math.max(...rects.map((r) => r.bottom)) };
    }
    const fg = parseColor(isSvg ? cs.fill : cs.color) || [0, 0, 0, 1];
    const fo = isSvg ? parseFloat(cs.fillOpacity) : 1;
    const root = isSvg ? el.ownerSVGElement.getBoundingClientRect() : null;
    out.push({
      texture: false, raw, text: raw.replace(/\\s+/g, ' ').trim(), chain,
      x0: box.x0, y0: box.y0, x1: box.x1, y1: box.y1, opacity: op,
      fontSize: parseFloat(cs.fontSize), fontWeight: cs.fontWeight, fontFamily: cs.fontFamily,
      lineHeight: cs.lineHeight, letterSpacing: cs.letterSpacing, fontVariantNumeric: cs.fontVariantNumeric,
      color: fg, fillOpacity: fo, bg: bgOf(el, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2), isSvg,
      svg: isSvg ? { x: parseFloat(el.getAttribute('x') || 0), y: parseFloat(el.getAttribute('y') || 0),
                     anchor: el.getAttribute('text-anchor') || 'start', baseline: cs.dominantBaseline, rootX: root.left, rootY: root.top } : null,
      tag: el.tagName, cls: el.getAttribute('class') || '', id: el.id || ''
    });
  }
  return out;
}"""

PROBES_JS = """(boxes) => {
  const NS = 'http://www.w3.org/2000/svg';
  const old = document.getElementById('__probe'); if (old) old.remove();
  const layer = document.createElement('div'); layer.id = '__probe';
  layer.style.cssText = 'position:fixed;left:0;top:0;width:100vw;height:100vh;z-index:2147483647;pointer-events:none;';
  document.body.appendChild(layer);
  const out = [];
  boxes.forEach((b) => {
    const rgb = (c) => `rgb(${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])})`;
    if (!b.isSvg) {
      const s = document.createElement('span');
      s.style.cssText = `position:absolute;left:${b.x0}px;top:${b.y0}px;margin:0;padding:0;border:0;white-space:pre;` +
        `font-family:${b.fontFamily};font-size:${b.fontSize}px;font-weight:${b.fontWeight};line-height:${b.lineHeight};` +
        `letter-spacing:${b.letterSpacing};font-variant-numeric:${b.fontVariantNumeric};color:${rgb(b.color)};background:${rgb(b.bg)};`;
      s.textContent = b.raw; layer.appendChild(s);
      const rg = document.createRange(); rg.selectNodeContents(s.firstChild);
      const r = rg.getBoundingClientRect();
      s.style.left = (parseFloat(s.style.left) + (b.x0 - r.left)) + 'px';
      s.style.top = (parseFloat(s.style.top) + (b.y0 - r.top)) + 'px';
      out.push({ i: b.i, h: rg.getBoundingClientRect().height });
    } else {
      const svg = document.createElementNS(NS, 'svg');
      svg.setAttribute('width', innerWidth); svg.setAttribute('height', innerHeight);
      svg.style.cssText = 'position:absolute;left:0;top:0;overflow:visible;';
      const rect = document.createElementNS(NS, 'rect');
      rect.setAttribute('x', b.x0 - 2); rect.setAttribute('y', b.y0 - 2);
      rect.setAttribute('width', b.x1 - b.x0 + 4); rect.setAttribute('height', b.y1 - b.y0 + 4);
      rect.setAttribute('fill', rgb(b.bg));
      const t = document.createElementNS(NS, 'text');
      t.setAttribute('x', b.svg.rootX + b.svg.x); t.setAttribute('y', b.svg.rootY + b.svg.y);
      t.setAttribute('text-anchor', b.svg.anchor); t.setAttribute('font-size', b.fontSize);
      t.setAttribute('font-family', b.fontFamily); t.setAttribute('font-weight', b.fontWeight);
      t.setAttribute('letter-spacing', b.letterSpacing); t.setAttribute('fill', rgb(b.color));
      t.style.dominantBaseline = b.svg.baseline;
      t.textContent = b.raw;
      svg.appendChild(rect); svg.appendChild(t); layer.appendChild(svg);
      const bb = t.getBBox();
      t.setAttribute('x', parseFloat(t.getAttribute('x')) + (b.x0 - bb.x));
      t.setAttribute('y', parseFloat(t.getAttribute('y')) + (b.y0 - bb.y));
      out.push({ i: b.i, h: t.getBBox().height });
    }
  });
  return out;
}"""

PALETTE_JS = """(cfg) => {
  const parseColor = (s) => {
    if (!s || s === 'none' || s === 'transparent') return null;
    const h = s.match(/^#([0-9a-f]{6})$/i);
    if (h) return [parseInt(h[1].slice(0, 2), 16), parseInt(h[1].slice(2, 4), 16), parseInt(h[1].slice(4, 6), 16), 1];
    const m = s.match(/^rgba?\\(\\s*([\\d.]+)[,\\s]+([\\d.]+)[,\\s]+([\\d.]+)(?:[,/\\s]+([\\d.]+))?\\s*\\)$/);
    if (!m) return null;
    return [Math.round(+m[1]), Math.round(+m[2]), Math.round(+m[3]), m[4] === undefined ? 1 : +m[4]];
  };
  const sel = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.getAttribute('class') ? '.' + el.getAttribute('class').trim().split(/\\s+/).join('.') : '');
  const vars = {};
  cfg.varNames.forEach((n) => { const c = parseColor(getComputedStyle(document.documentElement).getPropertyValue(n).trim()); if (c) vars[n] = c; });
  const items = [];
  for (const el of document.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility !== 'visible') continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    let op = 1;
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) op *= parseFloat(getComputedStyle(p).opacity);
    if (op <= 0) continue;
    const props = ['color', 'backgroundColor', 'outlineColor', 'fill', 'stroke'];
    ['Top', 'Right', 'Bottom', 'Left'].forEach((s) => { if (parseFloat(cs['border' + s + 'Width']) > 0) props.push('border' + s + 'Color'); });
    for (const p of props) {
      const c = parseColor(cs[p]);
      if (!c || c[3] <= 0) continue;
      items.push({ sel: sel(el), prop: p, c, accent: el.matches('.row.is-selected .row__bar, .row.is-selected .row__badge, .row.is-selected .row__rank, .line-layer.is-selected .line, .line-layer.is-selected .area, .line-layer.is-selected .pt__dot, .pt.is-current .pt__dot, .cursor, #btn-play, #progress-fill') });
    }
  }
  return { vars, items };
}"""

TYPO_JS = """(spec) => {
  const qa = (s) => [...document.querySelectorAll(s)];
  const px = (v) => Math.round(parseFloat(v) * 100) / 100;
  const textEls = (s) => qa(s).filter((el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.nodeValue.trim()));
  const one = (el) => { const cs = getComputedStyle(el); return { fs: px(cs.fontSize), lh: cs.lineHeight, fw: cs.fontWeight, svg: el instanceof SVGElement }; };
  const roles = [
    ['h1#page-title', spec.title], ['.panel h2', spec.section], ['#page-sub', spec.aux], ['.readout__label', spec.aux],
    ['.readout__value', spec.title], ['.panel figcaption span', spec.aux], ['.district__label', spec.aux],
    ['#rd-total', spec.title], ['.readout__unit', spec.aux], ['.tip__num', spec.bodyBold], ['.tip__unit', spec.aux],
    ['#btn-play', spec.bodyBold], ['.speed button', spec.body600], ['.tip__main', spec.bodyBold], ['.tip__head', spec.aux], ['.tip__sub', spec.aux],
    ['#district', spec.body], ['.row:not(.is-selected) .row__name', spec.body], ['.row:not(.is-selected) .row__value', spec.body],
    ['.row.is-selected .row__name', spec.bodyBold], ['.row.is-selected .row__value', spec.bodyBold],
    ['.row__rank', spec.aux], ['.ytick', spec.aux], ['.xtick', spec.aux]
  ];
  const roleOut = [];
  roles.forEach(([s, want]) => textEls(s).forEach((el) => { const g = one(el); roleOut.push({ sel: s, want, got: g }); }));
  const sw = (s) => qa(s).map((el) => ({ sel: s, v: getComputedStyle(el).strokeWidth }));
  const bw = (s) => qa(s).map((el) => { const cs = getComputedStyle(el); return { sel: s, v: [cs.borderTopWidth, cs.borderRightWidth, cs.borderBottomWidth, cs.borderLeftWidth] }; });
  const pg = getComputedStyle(qa('.page')[0]), pn = getComputedStyle(qa('.panel')[0]), ch = getComputedStyle(qa('.charts')[0]);
  const rad = (s) => qa(s).map((el) => { const cs = getComputedStyle(el); return { sel: s, v: cs.borderTopLeftRadius }; });
  return {
    roles: roleOut,
    strokes: [].concat(sw('#line .gridline'), sw('#line .axis-x'), sw('#race .axis-base'), sw('#line .cursor'), sw('#race .row__badge'), sw('#line .line')),
    borders: bw('.panel').concat(bw('.tip')),
    space: { padX: [pg.paddingLeft, pg.paddingRight], padY: [pg.paddingTop, pg.paddingBottom], rowGap: pg.rowGap, colGap: ch.columnGap,
             panel: [pn.paddingTop, pn.paddingRight, pn.paddingBottom, pn.paddingLeft] },
    radius: rad('.panel').concat(rad('#btn-play'), rad('.speed button'), rad('#district'), rad('.tip'), rad('.progress__track'), rad('.progress__fill')),
    barRx: qa('#race .row__bar').map((el) => el.getAttribute('rx')),
    accent: { btn: getComputedStyle(qa('#btn-play')[0]).backgroundColor, dot: getComputedStyle(qa('#line .pt.is-current .pt__dot')[0]).fill,
              cursor: getComputedStyle(qa('#line .cursor')[0]).stroke },
    easing: qa('*').filter((el) => getComputedStyle(el).display !== 'none').map((el) => { const cs = getComputedStyle(el);
      return { sel: el.tagName.toLowerCase() + (el.id ? '#' + el.id : ''), td: cs.transitionDuration, tf: cs.transitionTimingFunction, an: cs.animationName, af: cs.animationTimingFunction, ad: cs.animationDuration }; })
      .filter((e) => e.td.split(',').some((d) => parseFloat(d) > 0) || (e.an && e.an !== 'none'))
  };
}"""

SEEK_JS = """(t) => {
  const st = (window.__gate = window.__gate || { starts: new WeakMap() });
  const seen = [];
  for (const a of document.getAnimations()) {
    let s = st.starts.get(a);
    if (s === undefined) { s = t; st.starts.set(a, s); }
    const tm = a.effect.getTiming();
    const tg = a.effect.target;
    seen.push({ dur: tm.duration, delay: tm.delay || 0, easing: tm.easing, target: tg ? (tg.id || tg.getAttribute('class') || tg.tagName) : '',
                props: a.effect.getKeyframes().map((k) => Object.keys(k).filter((p) => !['offset', 'computedOffset', 'easing', 'composite'].includes(p)).join('+')) });
    if (t - s >= (tm.delay || 0) + tm.duration) { a.finish(); continue; }
    a.pause();
    a.currentTime = t - s;
  }
  return seen;
}"""

SETTLE_JS = "() => document.getAnimations().forEach((a) => { try { a.finish(); } catch (e) {} })"

REF_JS = """() => {
  const qa = (s) => [...document.querySelectorAll(s)];
  const root = document.documentElement.getBoundingClientRect();
  const race = qa('#race')[0], line = qa('#line')[0];
  const num = (el, k) => parseFloat(el.getAttribute(k));
  const rx = root.left + num(race, 'x'), ry = root.top + num(race, 'y'), lx = root.left + num(line, 'x'), ly = root.top + num(line, 'y');
  return {
    rows: qa('#race .row').map((g) => { const b = g.querySelector('.row__bar').getBoundingClientRect(), l = g.querySelector('.row__lane').getBoundingClientRect();
      return { key: g.dataset.district, w: b.width, x: b.left - rx, cy: b.top + b.height / 2 - ry, lane: l.width, h: b.height }; }),
    dots: qa('#line .pt__dot').map((d) => { const b = d.getBoundingClientRect(); return { cx: b.left + b.width / 2 - lx, cy: b.top + b.height / 2 - ly }; }),
    size: [num(race, 'width'), num(race, 'height'), num(line, 'width'), num(line, 'height')]
  };
}"""


# --------------------------------------------------------------------------- 浏览器辅助

class Page:
    def __init__(self, page, base_url: str, clock: bool):
        self.page = page
        self.ctx = page.context
        self.base_url = base_url
        self.clock = clock
        self.errors: list[str] = []
        self.requests: list[str] = []
        self.failed: list[str] = []
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", lambda r: self.requests.append(r.url))
        page.on("requestfailed", lambda r: self.failed.append(r.url))

    def settle(self) -> None:
        self.page.evaluate(SETTLE_JS)

    def state(self) -> dict:
        return self.page.evaluate(STATE_JS)

    def boxes(self) -> list[dict]:
        return self.page.evaluate(TEXT_BOXES_JS)

    def shot(self) -> Shot:
        return Shot(self.page.screenshot())

    def center(self, selector: str) -> tuple[float, float]:
        b = self.page.locator(selector).bounding_box()
        if not b:
            raise Skip(f"找不到元素 {selector}")
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def click(self, selector: str) -> None:
        x, y = self.center(selector)
        self.page.mouse.click(x, y)

    def run_for(self, ms: int) -> None:
        self.page.clock.run_for(ms)

    def select(self, value: str, real: bool = False) -> None:
        if real:
            self.page.select_option("#district", value)
        else:
            self.page.evaluate("(v) => { const s = document.getElementById('district'); s.value = v; s.dispatchEvent(new Event('change', { bubbles: true })); }", value)

    def drag_to(self, value: int) -> int:
        """真实鼠标拖动进度条滑块到指定月份；差一格时用方向键微调。"""
        b = self.page.locator("#progress").bounding_box()
        y = b["y"] + b["height"] / 2
        cur = int(self.page.evaluate("document.getElementById('progress').value"))
        x0 = b["x"] + THUMB / 2 + (cur - 1) / 23 * (b["width"] - THUMB)
        x1 = b["x"] + THUMB / 2 + (value - 1) / 23 * (b["width"] - THUMB)
        self.page.mouse.move(x0, y)
        self.page.mouse.down()
        for k in range(1, 7):
            self.page.mouse.move(x0 + (x1 - x0) * k / 6, y)
        self.page.mouse.up()
        got = int(self.page.evaluate("document.getElementById('progress').value"))
        if got != value:
            self.page.evaluate("document.getElementById('progress').focus()")
            for _ in range(30):
                if got == value:
                    break
                self.page.keyboard.press("ArrowRight" if got < value else "ArrowLeft")
                got = int(self.page.evaluate("document.getElementById('progress').value"))
        return got

    def key_to(self, value: int) -> None:
        """键盘把进度条设到指定月份（Home 后按右方向键）。"""
        self.page.evaluate("document.getElementById('progress').focus()")
        self.page.keyboard.press("Home")
        for _ in range(value - 1):
            self.page.keyboard.press("ArrowRight")


def open_page(browser, url: str, vw: int, vh: int, clock: bool = True, scale: float = 1.0) -> Page:
    ctx = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=scale)
    page = ctx.new_page()
    pg = Page(page, url.rsplit("/", 1)[0] + "/", clock)
    if clock:
        page.clock.install(time=CLOCK_T0)
    try:
        page.goto(url, wait_until="load")
    except Exception as e:  # 页面打不开
        ctx.close()
        raise Skip(f"页面打不开：{e}")
    if clock:
        page.clock.pause_at(CLOCK_T1)
    pg.settle()
    return pg


# --------------------------------------------------------------------------- 静态判据

def _stream_path(fd: int) -> str | None:
    """stdout / stderr 被重定向到的文件路径。Windows 上 fstat 给不出 (st_dev, st_ino)，改用句柄反查；管道与控制台取不到。"""
    if os.name != "nt":
        try:
            return os.path.normcase(os.readlink(f"/proc/self/fd/{fd}"))
        except OSError:
            return None
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        handle = msvcrt.get_osfhandle(fd)
        fn = ctypes.windll.kernel32.GetFinalPathNameByHandleW
        fn.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        fn.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(32768)
        n = fn(wintypes.HANDLE(handle), buf, len(buf), 0)
        if not n or n >= len(buf):
            return None
        name = buf.value
    except Exception:
        return None
    if name.startswith("\\\\?\\"):
        name = name[4:]
    if not os.path.isabs(name) or name.startswith("\\\\.\\"):     # 设备路径（管道、控制台）不是文件
        return None
    return os.path.normcase(os.path.normpath(name))


def output_targets() -> tuple[set[tuple[int, int]], set[str]]:
    """判定脚本自己的输出目标：stdout / stderr 被重定向到的文件，用 (st_dev, st_ino) 与路径两种方式识别。"""
    ids: set[tuple[int, int]] = set()
    paths: set[str] = set()
    for stream in (sys.stdout, sys.stderr):
        try:
            fd = stream.fileno()
        except (OSError, ValueError, AttributeError):
            continue
        try:
            st = os.fstat(fd)
            if st.st_ino:
                ids.add((st.st_dev, st.st_ino))
        except OSError:
            pass
        path = _stream_path(fd)
        if path:
            paths.add(path)
    return ids, paths


HEADER = "== 11669 判定 =="


def looks_like_output(p: Path) -> bool:
    """文件的首个非空行是不是判定脚本的表头（按 UTF-8、UTF-16、GBK 依次试读）。"""
    try:
        raw = p.read_bytes()[:512]
    except OSError:
        return False
    for enc in ("utf-8", "utf-16", "gbk"):
        try:
            text = raw.decode(enc, errors="ignore")
        except (LookupError, UnicodeDecodeError):
            continue
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        if first == HEADER:
            return True
    return False


def ignored_output(p: Path, targets: tuple[set[tuple[int, int]], set[str]]) -> str:
    """这个文件是不是判定脚本自己的输出文件？返回 ''（不是）、'句柄'（stdout/stderr 直指它）、
    '占用'（被重定向它的 shell 持有）或 '内容'（首个非空行是判定表头）。"""
    ids, paths = targets
    if paths:
        try:
            if os.path.normcase(str(p.resolve())) in paths:
                return "句柄"
        except OSError:
            pass
    if ids:
        try:
            st = p.stat()
        except OSError:
            return ""
        if (st.st_dev, st.st_ino) in ids:
            return "句柄"
    # 有的 shell（如 PowerShell）把输出经管道收走、再由自己写进目标文件：子进程拿不到目标文件的句柄，
    # 但目标文件正被那个 shell 打开着写，别的进程打不开它。
    try:
        if not os.access(p, os.W_OK):
            return ""                       # 只读属性或没有写权限：不是被占用
        fd = os.open(p, os.O_RDWR)
    except PermissionError:
        return "占用"
    except OSError:
        return ""
    os.close(fd)
    return "内容" if looks_like_output(p) else ""


def walk_files(root: Path, ignore: tuple[set[tuple[int, int]], set[str]] | None = None) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if not p.is_file():
            continue
        # 合同清单里的文件永不忽略；清单外的文件若正是判定脚本自己的输出文件，不算仓库里的多余文件
        if ignore and p.relative_to(REPO_DIR).as_posix() not in CONTRACT_SET and ignored_output(p, ignore):
            continue
        out.append(p)
    return out


def check_a1(data: Data, ignore: tuple[set[tuple[int, int]], set[str]]) -> Result:
    r = Result("A1", "目录与文件清单")
    actual = [p.relative_to(TASK_DIR).as_posix() for p in walk_files(TASK_DIR, ignore)]
    missing = [f for f in CONTRACT_FILES if f not in actual]
    extra = [f for f in actual if f not in CONTRACT_FILES]
    r.need(not missing, f"缺文件：{missing}")
    r.need(not extra, f"清单外多出文件：{extra}")
    root_extra = sorted(p.name for p in REPO_DIR.iterdir() if p.is_file() and p.name != ".gitattributes" and not ignored_output(p, ignore))
    r.need(not root_extra, f"仓库根目录多出文件：{root_extra}")
    parts = [d for d in ("01-brief", "02-inputs", "03-reference", "04-rubric") if (TASK_DIR / d).is_dir()]
    r.need(len(parts) == 4, f"四部分目录不全：{parts}")
    ga = REPO_DIR / ".gitattributes"
    r.need(ga.is_file() and "* text=auto eol=lf" in ga.read_text(encoding="utf-8"), "仓库根目录缺 .gitattributes（* text=auto eol=lf）")
    bad = []
    files = walk_files(REPO_DIR, ignore)
    for p in files:
        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf") or b"\r" in raw:
            bad.append(p.relative_to(REPO_DIR).as_posix())
        else:
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                bad.append(p.relative_to(REPO_DIR).as_posix())
    r.need(not bad, f"不是 UTF-8 无 BOM / LF 的文件：{bad}")
    r.add(f"task/ 下 {len(actual)} 个文件，清单 {len(CONTRACT_FILES)} 个；四部分 {len(parts)}/4；文本规范检查 {len(files)} 个文件")
    ignored = [(p.relative_to(REPO_DIR).as_posix(), why) for p in walk_files(REPO_DIR)
               if p.relative_to(REPO_DIR).as_posix() not in CONTRACT_SET and (why := ignored_output(p, ignore))]
    if ignored:
        ways = sorted({why for _, why in ignored})
        tail = "" if ways == ["句柄"] else "（" + "、".join({"占用": "shell 占用", "内容": "表头内容"}[w] for w in ways if w != "句柄") + "）"
        r.add("已忽略判定输出文件 " + "、".join(n for n, _ in ignored) + tail)
    return r


def check_a3(data: Data) -> Result:
    r = Result("A3", "需求条目与 rubric 对应")
    brief = BRIEF.read_text(encoding="utf-8")
    rs = re.findall(r"^\|\s*(R\d+)\s*\|", brief, re.M)
    r.need(rs == [f"R{i}" for i in range(1, 10)], f"需求原文的 R 编号不是 R1–R9：{rs}")
    groups, mapping = parse_rubric()
    counts = {g: len(items) for g, items in groups.items()}
    for g, (_, want) in GROUPS.items():
        r.need(counts[g] == want, f"rubric 的「{g}」组有 {counts[g]} 条，应为 {want} 条")
    ids = []
    for g, items in groups.items():
        for it in items:
            ids.append(it["id"])
            r.need(bool(it["判定办法"]) and bool(it["达标线"]), f"{it['id']} 缺判定办法或达标线")
            r.need(it["断言"].strip(" `") == it["id"] and it["id"] in CHECKS, f"{it['id']} 的断言编号在 check.py 里找不到")
            refs = re.findall(r"R\d+", it["对应需求"])
            r.need(bool(refs) and all(x in rs for x in refs), f"{it['id']} 的对应需求为空或指向不存在的 R：{it['对应需求']}")
    r.need(len(ids) == len(set(ids)), "rubric 判据编号重复")
    appendix = set(re.findall(r"^\|\s*(A\d+)\s*\|", RUBRIC.read_text(encoding="utf-8"), re.M))
    for x in rs:
        r.need(x in mapping and bool(mapping[x]), f"{x} 在 rubric 对照表里没有判据")
        for cid in mapping.get(x, []):
            r.need(cid in ids or cid in appendix, f"{x} 对照到不存在的判据 {cid}")
    r.add(f"R1–R9 共 {len(rs)} 条；视觉 {counts.get('视觉', 0)}、功能 {counts.get('功能', 0)}、定量 {counts.get('定量', 0)}；{len(ids)} 条判据各配同名断言")
    return r


def check_a4(data: Data, ignore: tuple[set[tuple[int, int]], set[str]]) -> Result:
    r = Result("A4", "来源登记与数据可重现")
    text = LICENSES.read_text(encoding="utf-8")
    files = [p.relative_to(TASK_DIR).as_posix() for d in ("02-inputs", "03-reference") for p in walk_files(TASK_DIR / d, ignore)]
    missing = [f for f in files if f"`{f}`" not in text]
    r.need(not missing, f"未登记来源的文件：{missing}")
    for phrase in ("tools/gen_data.py", "自写", "系统自带", "训练", "评测", "改写"):
        r.need(phrase in text, f"来源与授权里缺「{phrase}」")
    readme = (REF_DIR / "README.md").read_text(encoding="utf-8")
    for cmd in ("python -m http.server 4173 --directory task/03-reference", "python -m http.server 4173 --directory 03-reference",
                "python task/tools/gen_data.py", "python tools/gen_data.py", "python task/04-rubric/check.py", "python 04-rubric/check.py"):
        r.need(cmd in readme, f"README 缺命令「{cmd}」")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        (tmp / "tools").mkdir()
        shutil.copy2(TASK_DIR / "tools" / "gen_data.py", tmp / "tools" / "gen_data.py")
        # 字节管道 + communicate() 读完再解码：子进程按自己的 locale 输出中文时，父进程不会在读线程里解码失败
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.Popen([sys.executable, str(tmp / "tools" / "gen_data.py")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        out, err = proc.communicate(timeout=120)
        same = []
        if proc.returncode != 0:
            r.problems.append("gen_data.py 重跑失败：" + err.decode("utf-8", "replace").strip()[:120])
        elif err.strip():
            r.problems.append("gen_data.py 重跑时写了 stderr：" + err.decode("utf-8", "replace").strip()[:120])
        else:
            for rel in ("02-inputs/bike_monthly.csv", "03-reference/src/rides.js", "02-inputs/参考图-终态.svg"):
                a, b = (TASK_DIR / rel).read_bytes(), (tmp / rel).read_bytes()
                if a != b:
                    same.append(rel)
            r.need(not same, f"gen_data.py 重跑结果与仓库里的文件不一致：{same}")
    r.add(f"登记 {len(files)} 个文件；gen_data.py 重跑 3 个数据文件逐字节一致")
    return r


def numeric_ranges(path: Path) -> tuple[tuple[str, ...], list[tuple[str, float, float, set[float]]]]:
    with path.open(encoding="utf-8", newline="") as f:
        rd = csv.reader(f)
        header = tuple(next(rd))
        cols: list[list[float]] = [[] for _ in header]
        for row in rd:
            for i, cell in enumerate(row[:len(header)]):
                try:
                    cols[i].append(float(cell))
                except ValueError:
                    pass
    return header, [(header[i], min(c), max(c), set(c)) for i, c in enumerate(cols) if c]


def check_a5(data: Data, siblings: Path | None) -> Result:
    r = Result("A5", "场景相符与数据形态")
    brief = BRIEF.read_text(encoding="utf-8")
    r.need("【本单场景】数据图表动画；难度：困难。" in brief, "需求原文缺「【本单场景】数据图表动画；难度：困难。」")
    title = next((ln for ln in brief.splitlines() if ln.startswith("> 题型：")), "")
    r.need(all(k in title for k in ("Visual Coding SVG 与动画", "数据图表动画", "困难")), f"需求原文的题型行不符：{title!r}")
    r.need(data.header == ["month", "district", "rides"], f"CSV 列名不是 month,district,rides：{data.header}")
    r.need(len(data.rows) == 96, f"CSV 数据行 {len(data.rows)} 行，应为 96 行")
    r.need(len(data.months) == 24 and len(data.districts) == 4, f"不是 24 个月 × 4 个区域：{len(data.months)} × {len(data.districts)}")
    pairs = {(m, d) for m, d, _ in data.rows}
    r.need(len(pairs) == 96, f"月份 × 区域的组合只有 {len(pairs)} 个")
    vals = [v for _, _, v in data.rows]
    r.need(all(v.isdigit() for v in vals), "rides 里有非整数")
    lo, hi = min(int(v) for v in vals), max(int(v) for v in vals)
    r.need(40000 <= lo and hi <= 600000, f"rides 超出 4 万–60 万：{lo}–{hi}")
    r.add(f"题型行相符；CSV {len(data.rows)} 行，{len(data.months)} 月 × {len(data.districts)} 区，rides {lo}–{hi}")
    if siblings is None:
        r.add("跨单比对：未指定 --siblings，未执行")
        return r
    mine = numeric_ranges(CSV_PATH)
    mine_cols = set(mine[0])
    my_lo, my_hi = mine[1][0][1], mine[1][0][2]
    my_values = {float(v) for _, _, v in data.rows}
    my_bytes = CSV_PATH.read_bytes()
    others, skipped = [], 0
    for d in sorted(siblings.iterdir()):
        if not d.is_dir():
            continue
        if SELF_TAG in d.name:
            continue                          # 本单自己：按单号识别，仓库挪了位置也认得
        if any(tag in d.name for tag in EXCLUDE_SIBLINGS):
            skipped += 1                      # 同题与同题型的单按任务说明不打开
            continue
        for cand in list((d / "repo" / "task" / "02-inputs").glob("*.csv")) + list((d / "02-inputs").glob("*.csv")):
            if cand.read_bytes() == my_bytes:
                continue                      # 与本单 CSV 逐字节相同的文件（本单的副本）不算其他单
            others.append((d.name, cand))
    same_cols, shared, magnitude = [], [], []
    for name, path in others:
        header, ranges = numeric_ranges(path)
        if set(header) == mine_cols:
            same_cols.append(name)
        for col, lo2, hi2, values in ranges:
            if lo2 <= my_hi and hi2 >= my_lo:
                magnitude.append(f"{name}:{col}")
            hit = my_values & values
            if hit:
                shared.append(f"{name}:{col}={sorted(int(v) for v in hit)[:3]}")
    r.need(not same_cols, f"与其他单的 CSV 列名集合相同：{same_cols}")
    r.need(not shared, f"本单的 rides 数值出现在其他单的数值列里：{shared[:5]}")
    r.add(f"跨单比对 {len(others)} 个 CSV（另 {skipped} 个同题单按任务说明不打开）：列名集合无相同，rides 的 {len(my_values)} 个数值无一重复；"
          f"与 {len(magnitude)} 个金额列有量级交集（单位不同）")
    return r


# --------------------------------------------------------------------------- 画面自检

def readcheck(boxes: list[dict], shot: Shot, vw: int, vh: int) -> tuple[list[str], str]:
    """文字离边、文字重叠、亮度标准差。返回 (问题列表, 实测串)。"""
    read = [b for b in boxes if not b["texture"]]
    problems: list[str] = []
    min_edge = float("inf")
    for b in read:
        if b["x1"] <= 0 or b["y1"] <= 0 or b["x0"] >= vw or b["y0"] >= vh:
            continue
        edge = min(b["x0"], b["y0"], vw - b["x1"], vh - b["y1"])
        min_edge = min(min_edge, edge)
        if edge < EDGE_PAD:
            problems.append(f"文字「{b['text'][:12]}」离视口边 {edge:.1f}px（< {EDGE_PAD}）")
    max_ov = 0.0
    for i in range(len(read)):
        for j in range(i + 1, len(read)):
            a, b = read[i], read[j]
            if a["chain"][0] in b["chain"] or b["chain"][0] in a["chain"]:
                continue
            iw = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            ih = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if iw <= 0 or ih <= 0:
                continue
            small = min((a["x1"] - a["x0"]) * (a["y1"] - a["y0"]), (b["x1"] - b["x0"]) * (b["y1"] - b["y0"]))
            ov = iw * ih / max(1.0, small)
            max_ov = max(max_ov, ov)
            if ov > OVERLAP_MAX:
                problems.append(f"文字「{a['text'][:10]}」与「{b['text'][:10]}」重叠 {ov * 100:.0f}%")
    _, std = shot.luma_full()
    if std < LUMA_STD_MIN:
        problems.append(f"截图亮度标准差 {std:.2f}（< {LUMA_STD_MIN}），疑似空帧")
    return problems, f"{len(read)}框 边距{min_edge:.1f} 重叠{max_ov * 100:.1f}% σ{std:.1f}"


def glyph_check(pg: Page, boxes: list[dict], shot: Shot, vw: int, vh: int, levels: dict[int, float]) -> tuple[list[str], str]:
    """在渲染帧上量每段文字的墨迹高度，与同位置、同字体、按规范字号渲染的探针比较。"""
    todo = []
    for i, b in enumerate(boxes):
        if b["texture"] or b["x0"] < 0 or b["y0"] < 0 or b["x1"] > vw or b["y1"] > vh:
            continue
        fs = round(b["fontSize"])
        if fs not in levels:
            continue
        item = {k: b[k] for k in ("raw", "x0", "y0", "x1", "y1", "fontFamily", "fontWeight", "lineHeight", "letterSpacing",
                                  "fontVariantNumeric", "color", "bg", "isSvg", "svg")}
        item.update(i=i, fontSize=float(fs))
        todo.append(item)
    if not todo:
        return ["没有可量的文字"], "0 段"
    probes = pg.page.evaluate(PROBES_JS, todo)
    probe_shot = Shot(pg.page.locator("#__probe").screenshot())
    pg.page.evaluate("() => document.getElementById('__probe').remove()")
    ref = {p["i"]: p["h"] for p in probes}
    problems: list[str] = []
    worst_px, worst_dom = float("inf"), float("inf")
    for item in todo:
        i = item["i"]
        box = (item["x0"], item["y0"], item["x1"], item["y1"])
        fg = tuple(item["color"][:3])
        bg = tuple(item["bg"])
        real_ink = shot.ink_rows(box, bg, fg)
        probe_ink = probe_shot.ink_rows(box, bg, fg)
        real_h = item["y1"] - item["y0"]
        if probe_ink <= 0 or ref.get(i, 0) <= 0:
            problems.append(f"探针没渲染出「{item['raw'][:10]}」")
            continue
        rpx = real_ink / probe_ink
        rdom = real_h / ref[i]
        worst_px, worst_dom = min(worst_px, rpx), min(worst_dom, rdom)
        if rpx < GLYPH_MIN or rdom < GLYPH_MIN:
            problems.append(f"「{item['raw'][:10]}」字高不足：墨迹 {real_ink}px/探针 {probe_ink}px，行框 {real_h:.1f}/{ref[i]:.1f}")
    return problems, f"{len(todo)}段 墨迹比最小{worst_px:.3f} 行框比最小{worst_dom:.3f}"


def is_linear(tf: str) -> bool:
    for tok in re.findall(r"[a-z-]+(?:\([^)]*\))?", tf):
        if tok.startswith("linear"):
            return True
        m = re.match(r"cubic-bezier\(([^)]*)\)", tok)
        if m:
            v = [float(x) for x in m.group(1).split(",")]
            if v == [0.0, 0.0, 1.0, 1.0]:
                return True
    return False


def check_palette(pg: Page, boxes: list[dict], shot: Shot, accent: str, settle: bool = True) -> tuple[list[str], str]:
    css = (REF_DIR / "assets" / "theme.css").read_text(encoding="utf-8")
    pal = pg.page.evaluate(PALETTE_JS, {"varNames": sorted(set(re.findall(r"(--[\w-]+)\s*:", css)))})
    problems: list[str] = []
    share = shot.blue_purple_share()
    if share >= BLUE_SHARE_MAX:
        problems.append(f"蓝紫像素占比 {share * 100:.1f}%（>= {BLUE_SHARE_MAX * 100:.0f}%）")
    var_vals = list(pal["vars"].values())
    off = []
    acc = [int(accent[i:i + 2], 16) for i in (0, 2, 4)]
    accent_els = set()
    for it in pal["items"]:
        c = it["c"]
        if any(v[0] == c[0] and v[1] == c[1] and v[2] == c[2] and abs(v[3] - c[3]) < 0.005 for v in var_vals):
            continue
        mx, mn = max(c[:3]), min(c[:3])
        if ((mx - mn) / mx < 0.30) if mx else True:
            continue
        off.append(f"{it['sel']}.{it['prop']}={c}")
    if off:
        problems.append(f"颜色不在 CSS 变量里且不是低饱和中性色：{off[:4]}")
    for it in pal["items"]:
        if it["c"][:3] == acc:
            accent_els.add(it["sel"])
            if not it["accent"]:
                problems.append(f"强调色出现在不该出现的地方：{it['sel']}.{it['prop']}")
    if "@font-face" in css or "url(" in css:
        problems.append("样式表里有 @font-face 或 url()，不是系统自带字体")
    min_c, worst, dimmed = float("inf"), "", 0
    for b in boxes:
        if b["texture"]:
            continue
        a = b["opacity"] * b["fillOpacity"] * b["color"][3]
        fg = tuple(b["color"][k] * a + b["bg"][k] * (1 - a) for k in range(3))
        cr = contrast(fg, tuple(b["bg"]))
        large = b["fontSize"] >= 24 or (b["fontSize"] >= 18.66 and int(b["fontWeight"]) >= 700)
        if cr < min_c:
            min_c, worst = cr, b["text"][:10]
        if a < 0.999:
            dimmed += 1                       # 过渡途中被压暗的文字：只报不判
            continue
        if cr < (3.0 if large else 4.5):
            problems.append(f"文字「{b['text'][:10]}」对比度 {cr:.2f}:1")
    tail = f"最低对比度{min_c:.2f}:1（{worst}）" + (f"，其中 {dimmed} 段压暗中只报不判" if dimmed else "")
    return problems, f"蓝紫{share * 100:.2f}% 颜色{len(pal['items'])}处 变量{len(var_vals)}个 强调色元素{len(accent_els)}个 {tail}"


def check_typo(pg: Page, spec: dict, shot: Shot | None = None) -> tuple[list[str], str]:
    s = spec["size"]
    by_size = {fs: (lh, fw) for fs, lh, fw in s.values()}
    args = {
        "title": s["页面标题"], "section": s["区块标题"], "aux": s["辅助文字"], "body": s["正文"],
        "bodyBold": (s["正文"][0], s["正文"][1], 700), "body600": (s["正文"][0], s["正文"][1], 600),
    }
    t = pg.page.evaluate(TYPO_JS, args)
    problems: list[str] = []
    for role in t["roles"]:
        want, got = role["want"], role["got"]
        if abs(got["fs"] - want[0]) > 0.01 or (not got["svg"] and abs(parse_px(got["lh"]) - want[1]) > 0.01) or int(got["fw"]) != want[2]:
            problems.append(f"{role['sel']} 字号/行高/字重 {got['fs']}/{got['lh']}/{got['fw']}，规范 {want[0]:g}/{want[1]:g}/{want[2]}")
    want_line = {"#line .gridline": spec["line"]["网格线"], "#line .axis-x": spec["line"]["坐标轴线"], "#race .axis-base": spec["line"]["坐标轴线"],
                 "#line .cursor": spec["line"]["当前月游标"], "#race .row__badge": spec["line"]["名次徽标描边"], "#line .line": spec["line"]["折线主线"]}
    for it in t["strokes"]:
        if abs(parse_px(it["v"]) - want_line[it["sel"]]) > 0.01:
            problems.append(f"{it['sel']} 线宽 {it['v']}，规范 {want_line[it['sel']]:g}px")
    for it in t["borders"]:
        want = spec["line"]["面板描边"] if it["sel"] == ".panel" else 1.0
        if any(abs(parse_px(v) - want) > 0.01 for v in it["v"]):
            problems.append(f"{it['sel']} 描边宽度 {it['v']}，规范 {want:g}px")
    sp = t["space"]
    want_space = {
        "padX": (spec["space"]["页面左右外边距"],) * 2, "padY": (spec["space"]["页面上下外边距"],) * 2,
        "rowGap": (spec["space"]["区块行间距"],), "colGap": (spec["space"]["两图间距"],),
        "panel": (spec["space"]["面板上内边距"], spec["space"]["面板左右内边距"], spec["space"]["面板下内边距"], spec["space"]["面板左右内边距"]),
    }
    for k, want in want_space.items():
        got = sp[k] if isinstance(sp[k], (list, tuple)) else [sp[k]]
        if any(abs(parse_px(g) - w) > 0.01 for g, w in zip(got, want)):
            problems.append(f"间距 {k} = {got}，规范 {want}")
    want_rad = {".panel": spec["radius"]["面板"], "#btn-play": spec["radius"]["控件"], ".speed button": spec["radius"]["控件"], "#district": spec["radius"]["控件"],
                ".tip": spec["radius"]["提示框"], ".progress__track": spec["radius"]["进度条轨道"], ".progress__fill": spec["radius"]["进度条轨道"]}
    for it in t["radius"]:
        if abs(parse_px(it["v"]) - want_rad[it["sel"]]) > 0.01:
            problems.append(f"{it['sel']} 圆角 {it['v']}，规范 {want_rad[it['sel']]:g}px")
    if shot is not None and not pg.page.evaluate("document.getElementById('progress').matches(':focus-visible')"):
        # 滑块圆钮：伪元素的计算样式读不到，改在渲染帧上量——圆心是强调色，左上角与圆钮旁边的底色相同
        # （滑块带键盘焦点环时，圆钮外侧是墨色环，这一项跳过）
        b = pg.page.locator("#progress").bounding_box()
        p = float(pg.page.evaluate("getComputedStyle(document.getElementById('progress-wrap')).getPropertyValue('--p')") or 0)
        left, top = b["x"] + (b["width"] - THUMB) * p, b["y"] + b["height"] / 2 - THUMB / 2

        def rgb(x: float, y: float) -> tuple[int, int, int]:
            i = int(round(y)) * shot.stride + int(round(x)) * shot.bpp
            return shot.pix[i], shot.pix[i + 1], shot.pix[i + 2]

        acc = spec["accent"]
        want = (int(acc[0:2], 16), int(acc[2:4], 16), int(acc[4:6], 16))
        centre, corner, ref = rgb(left + THUMB / 2, top + THUMB / 2), rgb(left + 1, top + 1), rgb(left - 3, top + 1)
        if not (all(abs(c - w) <= 6 for c, w in zip(centre, want)) and all(abs(c - r) <= 6 for c, r in zip(corner, ref))):
            problems.append(f"滑块圆钮不是圆形：圆心 {centre}、左上角 {corner}、旁边底色 {ref}")
    if any(abs(float(v) - spec["radius"]["条形"]) > 0.01 for v in t["barRx"]):
        problems.append(f"条形圆角 {t['barRx']}，规范 {spec['radius']['条形']:g}px")
    acc = f"rgb({int(spec['accent'][0:2], 16)}, {int(spec['accent'][2:4], 16)}, {int(spec['accent'][4:6], 16)})"
    for k, v in t["accent"].items():
        if v != acc:
            problems.append(f"强调色 {k} = {v}，规范 {acc}")
    durs = []
    for e in t["easing"]:
        if is_linear(e["tf"]) or is_linear(e["af"]):
            problems.append(f"{e['sel']} 用了 linear 缓动")
        raw_list = [s.strip() for s in (e["td"] or "").split(",")]
        if e["an"] and e["an"] != "none":
            raw_list += [s.strip() for s in (e["ad"] or "").split(",")]
        for s in raw_list:
            if s.endswith("s") and float(s[:-1]) > 0:
                ms = round(float(s[:-1]) * 1000, 3)
                durs.append(ms)
                if not (EASE_MS[0] <= ms <= EASE_MS[1]):
                    problems.append(f"{e['sel']} 的 CSS 过渡/动画时长 {ms:g}ms 不在 {EASE_MS[0]}–{EASE_MS[1]}ms")
    n = len(t["roles"]) + len(t["strokes"]) + len(t["borders"]) + len(t["radius"])
    return problems, f"样式核对 {n} 处；声明的过渡 {len(t['easing'])} 处均非线性、时长 {sorted(set(durs))}ms；层级字号 {sorted(by_size)}"


def parse_px(v) -> float:
    try:
        return float(str(v).replace("px", ""))
    except ValueError:
        return float("nan")


# --------------------------------------------------------------------------- 逐帧门禁

def luma_small(shot: Shot) -> list[float]:
    return [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in shot.downscale(320)]


def gate_metrics(frames: list[list[float]]) -> dict:
    diffs, still, fast = [], 0, 0
    for a, b in zip(frames, frames[1:]):
        d = [abs(x - y) for x, y in zip(a, b)]
        mean = sum(d) / len(d)
        changed = [x for x in d if x >= 12]
        diffs.append(mean)
        if not changed:
            still += 1
        elif len(changed) / len(d) >= 0.0005 and sum(changed) / len(changed) >= 9:
            fast += 1
    pairs = len(diffs)
    per_sec = [sum(diffs[i:i + 12]) for i in range(0, pairs, 12)]
    jump = 0.0
    for i, v in enumerate(diffs):
        near = sorted(diffs[max(0, i - 3):i + 4])
        jump = max(jump, v / max(0.25, near[len(near) // 2]))
    return {"pairs": pairs, "still": still / pairs, "fast": fast / pairs, "literal": sum(1 for v in diffs if v >= 9) / pairs,
            "min_sec": min(per_sec) if per_sec else 0.0, "max_sec": max(per_sec) if per_sec else 0.0, "jump": jump,
            "tail_static": not any(x >= 12 for x in [abs(p - q) for p, q in zip(frames[-2], frames[-1])])}


def run_gate(browser, url: str, anim_samples: list[dict]) -> tuple[list[str], str]:
    pg = open_page(browser, url, 1024, 768, clock=True, scale=0.5)
    page = pg.page

    def frames(n: int) -> list[list[float]]:
        out = [luma_small(pg.shot())]
        for f in range(1, n + 1):
            pg.run_for(FRAME_MS)
            anim_samples.extend(page.evaluate(SEEK_JS, f * FRAME_MS))
            out.append(luma_small(pg.shot()))
        return out

    pg.click("#speed button[data-speed='1']")
    pg.click("#btn-play")
    one = gate_metrics(frames(36))                      # 1× 档 3 个月：36 帧
    pg.click("#btn-play")
    pg.settle()
    pg.click("#speed button[data-speed='4']")
    pg.click("#btn-play")
    four = gate_metrics(frames(6))                      # 4× 档 2 个月：6 帧
    pg.click("#btn-play")
    pg.settle()
    pg.drag_to(23)
    pg.settle()
    pg.click("#btn-play")
    end = frames(9)                                     # 最后一个 225ms 播完，再看收束
    pg.ctx.close()
    endm = gate_metrics(end)
    changed = sum(1 for a, b in zip(end[3:8], end[4:9]) if any(abs(x - y) >= 12 for x, y in zip(a, b)))
    problems: list[str] = []
    if one["still"] > GATE_STILL_MAX_1X:
        problems.append(f"1× 窗口静止帧对占比 {one['still']:.2f}（> {GATE_STILL_MAX_1X}）")
    if one["fast"] < GATE_FAST_MIN:
        problems.append(f"1× 窗口快动帧对占比 {one['fast']:.3f}（< {GATE_FAST_MIN}）")
    if one["min_sec"] <= 0:
        problems.append("1× 窗口里有整秒没有运动")
    if four["still"] > GATE_STILL_MAX_4X:
        problems.append(f"4× 窗口静止帧对占比 {four['still']:.2f}（> {GATE_STILL_MAX_4X}）")
    if changed < 1:
        problems.append("播完后没有收束动作")
    if not endm["tail_static"]:
        problems.append("播完后没有停住")
    text = (f"1× 36 帧：静止 {one['still']:.2f} 快动 {one['fast']:.2f} 整帧差>=9 {one['literal']:.2f} 每秒运动最小 {one['min_sec']:.2f} 最大 {one['max_sec']:.2f} 跳变比 {one['jump']:.1f}；"
            f"4× 6 帧：静止 {four['still']:.2f} 快动 {four['fast']:.2f}；播完 9 帧：收束变化帧对 {changed}，末帧静止")
    return problems, text


# --------------------------------------------------------------------------- 页面场景

def state_capture(pg: Page, shots: Path | None, tag: str, name: str, spec: dict, deep: bool = False, typo: bool = False) -> dict:
    st = pg.state()
    boxes = pg.boxes()
    data = pg.page.screenshot()
    if shots is not None:
        d = shots / tag
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.png").write_bytes(data)
    shot = Shot(data)
    cap = {"st": st, "boxes": boxes, "shot": shot, "palette": check_palette(pg, boxes, shot, spec["accent"], settle=name != "02-playing")}
    if typo or deep:
        cap["typo"] = check_typo(pg, spec, shot)
    if deep:
        levels = {round(fs): fs for fs, _, _ in spec["size"].values()}
        cap["glyph"] = glyph_check(pg, boxes, shot, st["inner"][0], st["inner"][1], levels)
    return cap


def capture_playing(pg: Page, shots: Path | None, tag: str, name: str, spec: dict) -> dict:
    """播放中：推进一个月后把全部过渡定格在 120 毫秒处取图（新数据点已弹入，换位行正在交叉）。"""
    pg.click("#speed button[data-speed='1']")
    pg.click("#btn-play")
    pg.run_for(TICK_MS)
    pg.page.evaluate("() => document.getAnimations().forEach((a) => { a.pause(); a.currentTime = 120; })")
    cap = state_capture(pg, shots, tag, name, spec)
    pg.settle()
    pg.click("#btn-play")
    pg.settle()
    return cap


def capture_east_tip(pg: Page, shots: Path | None, tag: str, name: str, spec: dict, anim_samples: list[dict]) -> dict:
    pg.drag_to(18)
    pg.settle()
    pg.select("城东")
    pg.settle()
    pg.page.evaluate("() => { const a = document.activeElement; if (a && a !== document.body) a.blur(); }")   # 这一帧是鼠标悬停态，不带键盘焦点
    x, y = pg.center("#race .row.is-selected .row__bar")
    pg.page.mouse.move(x, y)
    anim_samples.extend(pg.state()["anims"])      # 提示框的 CSS 过渡正在跑：settle 之前采
    pg.settle()
    return state_capture(pg, shots, tag, name, spec, deep=True)


def capture_final(pg: Page, shots: Path | None, tag: str, name: str, spec: dict) -> dict:
    pg.select("all")
    pg.settle()
    pg.drag_to(20)
    pg.settle()
    pg.click("#speed button[data-speed='4']")
    pg.click("#btn-play")
    pg.run_for(4 * TICK_MS // 4)
    pg.settle()
    return state_capture(pg, shots, tag, name, spec, deep=True)


def check_v1(caps: dict) -> Result:
    r = Result("V1", "同屏与不相交")
    for key, cap in caps.items():
        st = cap["st"]
        vw, vh = st["inner"]
        if st["scrollW"] > vw:
            r.problems.append(f"{key}：横向滚动（scrollWidth {st['scrollW']} > {vw}）")
        boxes = [st["boxes"]["controls"], st["boxes"]["race"], st["boxes"]["line"]]
        for nm, b in zip(("控件栏", "竞速图", "折线图"), boxes):
            if b["x"] < 0 or b["y"] < 0 or b["x"] + b["w"] > vw or b["y"] + b["h"] > vh:
                r.problems.append(f"{key}：{nm}不在视口内 {b}")
        for i in range(3):
            for j in range(i + 1, 3):
                a, b = boxes[i], boxes[j]
                if min(a["x"] + a["w"], b["x"] + b["w"]) > max(a["x"], b["x"]) and min(a["y"] + a["h"], b["y"] + b["h"]) > max(a["y"], b["y"]):
                    r.problems.append(f"{key}：包围盒相交 {i}-{j}")
        r.add(f"{key}: 滚动宽 {st['scrollW']}/{vw}，三框同屏")
    return r


def check_v2(caps: dict) -> Result:
    r = Result("V2", "文字安全区与不重叠")
    for key, cap in caps.items():
        vw, vh = cap["st"]["inner"]
        problems, text = readcheck(cap["boxes"], cap["shot"], vw, vh)
        r.problems.extend(f"{key}：{p}" for p in problems)
        r.add(f"{key}: {text}")
    return r


def check_v3(caps: dict, gate: tuple[list[str], str], anim_samples: list[dict], tick_sample: list[dict], data: Data, spec: dict) -> Result:
    r = Result("V3", "版式与动效规范")
    for key, cap in caps.items():
        for name in ("glyph", "typo"):
            if name not in cap:
                continue
            problems, text = cap[name]
            r.problems.extend(f"{key}：{p}" for p in problems)
            r.add(f"{key} {text}")
    seen, n = set(), 0
    for a in anim_samples:
        sig = (a["target"], tuple(a["props"]), a["dur"], a["delay"], a["easing"])
        if sig in seen:
            continue
        seen.add(sig)
        n += 1
        if is_linear(a["easing"]):
            r.problems.append(f"过渡用了 linear：{a['target']} {a['props']}")
        if not (EASE_MS[0] <= a["dur"] <= EASE_MS[1]):
            r.problems.append(f"过渡时长 {a['dur']}ms 不在 120–280ms：{a['target']} {a['props']}")
    # 第一个月的条形过渡：宽度确实变了的条形，按当月名次错峰起步，每个 tween_ms
    stagger, tween = spec["stagger"], spec["tween_ms"]
    bars = {a["target"].split(":")[1]: a for a in tick_sample if a["target"].startswith("row__bar:") and "width" in a["props"]}
    rank2 = data.rank(2)
    top1, top2 = max(data.rides[d][0] for d in data.districts), max(data.rides[d][1] for d in data.districts)
    moved = sorted(d for d in data.districts if data.rides[d][0] / top1 != data.rides[d][1] / top2)
    wrong = [f"{d}:{a['delay']}ms/{a['dur']}ms" for d, a in bars.items() if a["delay"] != stagger[rank2[d] - 1] or a["dur"] != tween]
    if sorted(bars) == moved and not wrong:
        r.add(f"条形错峰 {'/'.join(str(bars[d]['delay']) for d in sorted(bars, key=lambda d: rank2[d]))}ms，各 {tween}ms")
    else:
        r.problems.append(f"第一个月的条形过渡与「按名次错峰 {'/'.join(map(str, stagger))}ms、各 {tween}ms」不符：应有 {moved}，实有 {sorted(bars)}，不符 {wrong}")
    r.add(f"采样过渡 {n} 种，时长 {EASE_MS[0]}–{EASE_MS[1]}ms，均非线性")
    r.problems.extend(gate[0])
    r.add(gate[1])
    return r


def check_v4(caps: dict) -> Result:
    r = Result("V4", "色板纪律")
    for key, cap in caps.items():
        problems, text = cap["palette"]
        r.problems.extend(f"{key}：{p}" for p in problems)
        r.add(f"{key}: {text}")
    return r


def bars_check(data: Data, st: dict, month: int) -> tuple[list[str], str]:
    vals = {d: data.rides[d][month - 1] for d in data.districts}
    top = max(vals.values())
    problems, worst = [], 0.0
    for row in st["rows"]:
        want = vals[row["key"]] / top * row["lane"]["w"]
        diff = abs(row["bar"]["w"] - want)
        worst = max(worst, diff)
        if diff > PX_TOL:
            problems.append(f"{month} 月 {row['key']} 条形 {row['bar']['w']:.2f}px，应为 {want:.2f}px")
        if abs(row["bar"]["x"] - row["lane"]["x"]) > 0.5:
            problems.append(f"{month} 月 {row['key']} 条形左端没对齐泳道")
        if row["value"] != fmt_int(vals[row["key"]]):
            problems.append(f"{month} 月 {row['key']} 数值标签 {row['value']} 应为 {fmt_int(vals[row['key']])}")
    return problems, f"{month}月 最大差 {worst:.2f}px"


def points_check(data: Data, st: dict, month: int, key: str, shot: Shot | None = None) -> tuple[list[str], str]:
    problems: list[str] = []
    series = data.series(key)
    dots = st["dots"]
    if len(dots) != month or [d["m"] for d in dots] != list(range(1, month + 1)):
        problems.append(f"数据点 {len(dots)} 个，应为 {month} 个且从第 1 个月连续")
    # 刻度步长与上限由 CSV 独立重算；绘图区上下沿取游标线的两端（不随纵轴缩放）
    step, y_max = nice_scale(max(series))
    want_ticks = [fmt_tick(v) for v in range(0, y_max + 1, step)]
    if st["ytick"] != want_ticks:
        problems.append(f"纵轴刻度 {st['ytick']}，应为 {want_ticks}")
    y_lo = st["cursor"]["y"]
    y_hi = y_lo + st["cursor"]["h"]
    grid_y = sorted(g["y"] for g in st["grid"])
    if len(grid_y) < 2 or abs(grid_y[0] - y_lo) > PX_TOL or abs(grid_y[-1] - y_hi) > PX_TOL:
        problems.append(f"网格线没有铺满绘图区：最上 {grid_y[0] if grid_y else -1:.1f}、最下 {grid_y[-1] if grid_y else -1:.1f}，绘图区 {y_lo:.1f}–{y_hi:.1f}")
    worst = 0.0
    for d in dots:
        want_y = y_hi - series[d["m"] - 1] / y_max * (y_hi - y_lo)
        worst = max(worst, abs(d["cy"] - want_y))
        if abs(d["cy"] - want_y) > PX_TOL:
            problems.append(f"{d['m']} 月点位纵坐标 {d['cy']:.1f}，应为 {want_y:.1f}")
    xs = [d["cx"] for d in dots]
    if len(xs) >= 2:
        step = (xs[-1] - xs[0]) / (len(xs) - 1)
        if any(abs((xs[i + 1] - xs[i]) - step) > 0.5 for i in range(len(xs) - 1)):
            problems.append("数据点横坐标不等距")
    if shot is not None:
        gx0, gx1 = st["grid"][0]["x0"], st["grid"][0]["x1"]
        right = shot.dark_pixels((st["cursor"]["x"] + 10, y_lo, gx1, y_hi))
        if right:
            problems.append(f"游标右侧还有 {right} 个深色像素，折线画过了当前月")
        if month >= 2:
            left = shot.dark_pixels((gx0, y_lo, st["cursor"]["x"] - 10, y_hi))
            if not left:
                problems.append("游标左侧没有折线墨迹")
    return problems, f"{month}月 点{len(dots)} 纵坐标最大差 {worst:.2f}px"


def ranks_check(data: Data, st: dict, month: int) -> tuple[list[str], str]:
    rank = data.rank(month)
    rows = sorted(st["rows"], key=lambda r: r["bar"]["y"])
    problems: list[str] = []
    if [r["key"] for r in rows] != [d for d in sorted(data.districts, key=lambda d: rank[d])]:
        problems.append(f"{month} 月行的顺序 {[r['key'] for r in rows]} 与名次不符")
    for row in st["rows"]:
        if row["rank"] != str(rank[row["key"]]):
            problems.append(f"{month} 月 {row['key']} 徽标 {row['rank']} 应为 {rank[row['key']]}")
    return problems, f"{month}月 " + "".join(str(rank[r["key"]]) for r in st["rows"])


def check_f1(pg: Page, anim_samples: list[dict], tick_sample: list[dict]) -> Result:
    r = Result("F1", "播放、暂停与续播")
    pg.click("#btn-play")
    pg.run_for(TICK_MS)
    s1 = pg.state()
    anim_samples.extend(s1["anims"])
    tick_sample.extend(s1["anims"])
    r.need(s1["prog"] == 2 and s1["btn"] == "暂停", f"步进 900ms 后月份 {s1['prog']}、按钮 {s1['btn']}")
    pg.run_for(TICK_MS - 1)
    s2 = pg.state()
    r.need(s2["prog"] == 2, f"再步进 899ms 月份变成 {s2['prog']}")
    pg.run_for(1)
    s3 = pg.state()
    r.need(s3["prog"] == 3, f"再步进 1ms 月份是 {s3['prog']}，应为 3")
    pg.click("#btn-play")
    pg.settle()
    paused = pg.state()
    r.need(paused["prog"] == 3 and paused["btn"] == "播放", f"暂停后月份 {paused['prog']}、按钮 {paused['btn']}")
    pg.run_for(5000)
    held = pg.state()
    r.need(held["prog"] == 3 and held["btn"] == "播放", f"暂停后步进 5000ms 月份变成 {held['prog']}")
    pg.click("#btn-play")
    pg.run_for(TICK_MS)
    back = pg.state()
    r.need(back["prog"] == 4 and back["btn"] == "暂停", f"续播 900ms 后月份 {back['prog']}，应从 3 继续到 4")
    pg.click("#btn-play")
    pg.settle()
    r.add(f"900ms→{s1['prog']}月，899ms 仍 {s2['prog']}月，暂停 5000ms 仍 {held['prog']}月，续播 900ms→{back['prog']}月")
    return r


def check_f3(pg: Page) -> Result:
    r = Result("F3", "速度档")
    seq = []

    def aria(s: dict, want: str) -> bool:
        ok = all((b[1] == "true") == (b[0] == want) for b in s["speed"])
        if not ok:
            r.problems.append(f"aria-checked 不符：{s['speed']}")
        return ok

    for speed, per in ((2, 450), (4, 225), (1, 900)):
        pg.click(f"#speed button[data-speed='{speed}']")
        pg.settle()
        s0 = pg.state()
        aria(s0, str(speed))
        pg.click("#btn-play")
        pg.run_for(per - 1)
        a = pg.state()
        pg.run_for(1)
        b = pg.state()
        pg.click("#btn-play")
        pg.settle()
        seq.append(f"{speed}× {per - 1}ms→{a['prog']} {per}ms→{b['prog']}")
        r.need(a["prog"] == s0["prog"], f"{speed}× 档步进 {per - 1}ms 月份从 {s0['prog']} 变成 {a['prog']}")
        r.need(b["prog"] == s0["prog"] + 1, f"{speed}× 档步进 {per}ms 月份 {b['prog']}，应为 {s0['prog'] + 1}")
    # 播放中切档：1× 播了 300ms 后切 4×，下一次推进立即按 225ms 算
    m = pg.state()["prog"]
    pg.click("#btn-play")
    pg.run_for(300)
    pg.click("#speed button[data-speed='4']")
    pg.run_for(1)
    c = pg.state()
    pg.run_for(149)
    d = pg.state()
    pg.click("#btn-play")
    pg.settle()
    r.need(c["prog"] == m + 1, f"播放中切 4× 后月份 {c['prog']}，应为 {m + 1}（立即生效）")
    r.need(d["prog"] == m + 2, f"切 4× 后再步进 149ms 月份 {d['prog']}，应为 {m + 2}")
    r.add("；".join(seq) + f"；播放中切 4×：{m}→{c['prog']}→{d['prog']}")
    return r


def check_f4(pg: Page, data: Data) -> Result:
    r = Result("F4", "进度条跳段")
    seq = []
    # 播放中拖动：先播 300ms，再拖到第 12 个月
    pg.click("#speed button[data-speed='1']")
    pg.click("#btn-play")
    pg.run_for(300)
    playing = pg.state()
    got = pg.drag_to(12)
    pg.settle()
    st = pg.state()
    r.need(playing["btn"] == "暂停", "点播放后按钮不是「暂停」")
    r.need(got == 12 and st["prog"] == 12 and st["btn"] == "播放" and len(st["dots"]) == 12,
           f"播放中拖到 12 月后月份 {st['prog']}、按钮 {st['btn']}、数据点 {len(st['dots'])}")
    pg.run_for(5000)
    held = pg.state()
    r.need(held["prog"] == 12, f"播放中拖到 12 月后再步进 5000ms 月份变成 {held['prog']}")
    seq.append(f"播放中12月/{len(st['dots'])}点/{st['readout']['yoy']}")
    for month in (18, 6, 20):
        got = pg.drag_to(month)
        pg.settle()
        st = pg.state()
        r.need(got == month and st["prog"] == month, f"拖到 {month}，滑块值 {got}、状态月份 {st['prog']}")
        r.need(st["btn"] == "播放", f"拖到 {month} 后按钮是 {st['btn']}，应为「播放」（暂停态）")
        r.need(len(st["dots"]) == month, f"拖到 {month} 后数据点 {len(st['dots'])} 个")
        r.need(st["readout"]["month"] == data.months[month - 1], f"拖到 {month} 后读数月份 {st['readout']['month']}")
        want_yoy = "无数据" if month <= 12 else fmt_yoy(data.totals[month - 1], data.totals[month - 13])
        r.need(st["readout"]["yoy"] == want_yoy, f"拖到 {month} 后同比 {st['readout']['yoy']}，应为 {want_yoy}")
        b = pg.page.locator("#progress").bounding_box()
        want_fill = THUMB / 2 + (month - 1) / 23 * (b["width"] - THUMB)
        r.need(abs(st["fill"]["w"] - want_fill) <= PX_TOL, f"拖到 {month} 后进度填充 {st['fill']['w']:.1f}px，应为 {want_fill:.1f}px")
        seq.append(f"{month}月/{len(st['dots'])}点/{st['readout']['yoy']}")
    r.add("拖到 " + "，".join(seq))
    return r


def series_from_dots(data: Data, st: dict) -> list[float]:
    ticks = sorted(zip((t["y"] for t in st["grid"]), st["ytick"]))
    def tv(text: str) -> float:
        return 0.0 if text == "0" else float(text.rstrip("万")) * 10000
    (y_lo, v_lo), (y_hi, v_hi) = (ticks[0][0], tv(ticks[0][1])), (ticks[-1][0], tv(ticks[-1][1]))
    return [v_lo + (d["cy"] - y_lo) / (y_hi - y_lo) * (v_hi - v_lo) for d in st["dots"]]


def check_f5(pg: Page, data: Data) -> Result:
    r = Result("F5", "区域下拉")
    pg.key_to(18)
    pg.settle()
    base = pg.state()
    snap = {}

    def probe(key: str) -> dict:
        pg.select(key)
        pg.settle()
        return pg.state()

    def verify(key: str, st: dict, label: str) -> None:
        series = data.series(key)
        i = 17
        r.need(st["readout"]["scope"] == ("全部区域" if key == "all" else key), f"{label}：读数范围 {st['readout']['scope']}")
        r.need(st["readout"]["total"] == fmt_int(series[i]), f"{label}：总量 {st['readout']['total']} 应为 {fmt_int(series[i])}")
        want_yoy = fmt_yoy(series[i], series[i - 12])
        r.need(st["readout"]["yoy"] == want_yoy, f"{label}：同比 {st['readout']['yoy']} 应为 {want_yoy}")
        got = series_from_dots(data, st)
        if len(got) != 18 or any(abs(a - b) > 3000 for a, b in zip(got, series[:18])):
            r.problems.append(f"{label}：折线点位与 {key} 序列不符")
        r.need(st["district"] == key and st["prog"] == 18, f"{label}：下拉值 {st['district']}、月份 {st['prog']}")
        if key == "all":
            r.need(all(row["cls"] == "row" for row in st["rows"]), f"{label}：全部区域时不应有选中或变淡的行")
            r.need(st["line"]["stroke"] != "rgb(194, 65, 12)", f"{label}：全部区域时折线不应是强调色")
        else:
            sel = [row for row in st["rows"] if row["key"] == key]
            r.need(len(sel) == 1 and "is-selected" in sel[0]["cls"] and sel[0]["barFill"] == "rgb(194, 65, 12)", f"{label}：选中行没有用强调色")
            r.need(all("is-ghost" in row["cls"] for row in st["rows"] if row["key"] != key), f"{label}：其余行没有变淡")
            r.need(st["line"]["stroke"] == "rgb(194, 65, 12)", f"{label}：折线应为强调色")

    east1 = probe("城东")
    verify("城东", east1, "选城东")
    back = probe("all")
    verify("all", back, "选回全部")
    r.need(back["readout"] == base["readout"] and len(back["dots"]) == len(base["dots"]), "选回全部后读数没有恢复到原来的全市合计")
    east2 = probe("城东")
    verify("城东", east2, "再选城东")
    r.need(east2["readout"] == east1["readout"] and [round(d["cy"], 1) for d in east2["dots"]] == [round(d["cy"], 1) for d in east1["dots"]]
           and [row["cls"] for row in east2["rows"]] == [row["cls"] for row in east1["rows"]], "再选城东与第一次不一致")
    port = probe("老港区")
    verify("老港区", port, "选老港区")
    pg.select("all")
    pg.settle()
    r.add(f"城东 {east1['readout']['total']}/{east1['readout']['yoy']}，全部 {back['readout']['total']}/{back['readout']['yoy']}，老港区 {port['readout']['total']}/{port['readout']['yoy']}；返回再进入一致")
    return r


def check_f6(pg: Page, data: Data, anim_samples: list[dict]) -> Result:
    r = Result("F6", "悬停提示框")
    month = pg.state()["prog"]
    rank = data.rank(month)
    key = "城东"
    i = month - 1
    tip = pg.state()["tips"]
    before = [t for t in tip if t["host"] == "race"][0]
    r.need(not before["on"] and before["op"] == 0, "没有悬停时提示框就显示着")
    x, y = pg.center(f"#race .row[data-district='{key}'] .row__bar")
    pg.page.mouse.move(x, y)
    anim_samples.extend(pg.state()["anims"])      # 提示框的 CSS 过渡：settle 之前采
    pg.settle()
    st = pg.state()
    t = [t for t in st["tips"] if t["host"] == "race"][0]
    want = f"{key} · {data.months[i]} {fmt_int(data.rides[key][i])}次 第 {rank[key]} 名 · 同比 {fmt_yoy(data.rides[key][i], data.rides[key][i - 12]) if i >= 12 else '无数据'}"
    r.need(t["on"] and t["op"] == 1, "悬停条形后提示框不可见")
    r.need(t["text"] == want, f"条形提示框文字「{t['text']}」应为「{want}」")
    lane = [row for row in st["rows"] if row["key"] == key][0]["lane"]
    inside = t["box"]["x"] >= lane["x"] - 0.5 and t["box"]["x"] + t["box"]["w"] <= lane["x"] + lane["w"] + 0.5
    r.need(inside, "条形提示框超出了绘图区")
    pg.page.mouse.move(300, 30)
    pg.settle()
    off = [t for t in pg.state()["tips"] if t["host"] == "race"][0]
    r.need(not off["on"] and off["op"] == 0, "移开后条形提示框没有消失")
    target = 9
    px, py = pg.center(f"#line .pt[data-month='{target}'] .pt__dot")
    pg.page.mouse.move(px, py)
    anim_samples.extend(pg.state()["anims"])
    pg.settle()
    st2 = pg.state()
    t2 = [t for t in st2["tips"] if t["host"] == "line"][0]
    want2 = f"{data.months[target - 1]} · 全部区域 {fmt_int(data.totals[target - 1])}次 同比 无数据"
    r.need(t2["on"] and t2["op"] == 1, "悬停数据点后提示框不可见")
    r.need(t2["text"] == want2, f"数据点提示框文字「{t2['text']}」应为「{want2}」")
    gx0, gx1 = st2["grid"][0]["x0"], st2["grid"][0]["x1"]
    r.need(t2["box"]["x"] >= gx0 - 0.5 and t2["box"]["x"] + t2["box"]["w"] <= gx1 + 0.5, "数据点提示框超出了绘图区")
    pg.page.mouse.move(300, 30)
    pg.settle()
    off2 = [t for t in pg.state()["tips"] if t["host"] == "line"][0]
    r.need(not off2["on"] and off2["op"] == 0, "移开后数据点提示框没有消失")
    r.add(f"条形「{t['text']}」；数据点「{t2['text']}」；移开即消失")
    return r


def check_f2(pg: Page, data: Data, anim_samples: list[dict]) -> Result:
    r = Result("F2", "播完停住与重播")
    pg.key_to(20)
    pg.settle()
    pg.click("#speed button[data-speed='4']")
    pg.click("#btn-play")
    pg.run_for(4 * (TICK_MS // 4))
    anim_samples.extend(pg.state()["anims"])
    pg.settle()
    fin = pg.state()
    r.need(fin["prog"] == 24 and fin["btn"] == "重播", f"播完后月份 {fin['prog']}、按钮 {fin['btn']}")
    r.need(len(fin["dots"]) == 24, f"播完后数据点 {len(fin['dots'])} 个")
    r.need(fin["readout"]["month"] == data.months[23], f"播完后读数月份 {fin['readout']['month']}")
    pg.run_for(5000)
    held = pg.state()
    r.need(held["prog"] == 24 and held["btn"] == "重播" and held["fill"]["w"] == fin["fill"]["w"], "播完后再步进 5000ms 进度又动了")
    pg.click("#btn-play")
    pg.settle()
    re = pg.state()
    r.need(re["prog"] == 1 and re["btn"] == "暂停" and len(re["dots"]) == 1, f"点重播后月份 {re['prog']}、按钮 {re['btn']}、数据点 {len(re['dots'])}")
    pg.run_for(TICK_MS // 4)
    again = pg.state()
    r.need(again["prog"] == 2 and again["btn"] == "暂停", f"重播后步进 225ms 月份 {again['prog']}")
    pg.click("#btn-play")
    pg.settle()
    r.add(f"播完停在 {fin['prog']} 月（按钮「{fin['btn']}」），再 5000ms 仍 {held['prog']} 月；重播→{re['prog']} 月，225ms→{again['prog']} 月")
    return r


def playing_points_check(caps: dict, accent: str, prefix: str) -> tuple[list[str], list[str]]:
    """播放中取帧：进度 p 时可见数据点数 = p，当前月数据点已弹出且为强调色。"""
    key = f"{prefix}/02-playing"
    if key not in caps:
        return [], []
    acc = "rgb(%d, %d, %d)" % tuple(int(accent[i:i + 2], 16) for i in (0, 2, 4))
    st, dots = caps[key]["st"], caps[key]["st"]["dots"]
    cur = [d for d in dots if d["cur"]]
    problems = []
    if not (len(dots) == st["prog"] and [d["m"] for d in dots] == list(range(1, st["prog"] + 1))):
        problems.append(f"{key}：进度 {st['prog']} 时可见数据点 {len(dots)} 个，应为 {st['prog']} 个")
    if not (len(cur) == 1 and cur[0]["m"] == st["prog"] and cur[0]["w"] > 0 and cur[0]["fill"] == acc):
        problems.append(f"{key}：当前月数据点不可见或不是强调色（{cur}）")
    return problems, [f"{prefix} 播放中 {len(dots)} 点、当前月数据点宽 {cur[0]['w']:.1f}px" if cur else f"{prefix} 播放中无当前月数据点"]


def check_quant(pg: Page, data: Data, caps: dict, f6_tip: str, tip_month: int, accent: str) -> tuple[Result, Result, Result, Result]:
    q1 = Result("Q1", "条形长度")
    q2 = Result("Q2", "同比")
    q3 = Result("Q3", "总量与数据完整性")
    q4 = Result("Q4", "名次与折线点位")

    # 播放中取帧：进度 p 时可见数据点数 = p，当前月数据点已弹出且为强调色
    pr, ms = playing_points_check(caps, accent, "1024x768")
    q4.problems.extend(pr)
    q4.measured.extend(ms)

    # Q1 / Q4：终态截图、第 1 个月截图，再加第 8、第 18 个月
    for month, key, cap in ((1, "all", caps["1024x768/01-initial"]), (24, "all", caps["1024x768/04-final"])):
        problems, text = bars_check(data, cap["st"], month)
        q1.problems.extend(problems)
        q1.add(text)
        problems, text = ranks_check(data, cap["st"], month)
        q4.problems.extend(problems)
        problems, text = points_check(data, cap["st"], month, key, cap["shot"])
        q4.problems.extend(problems)
        q4.add(text)
    for month in (8, 18):
        pg.key_to(month)
        pg.settle()
        st = pg.state()
        problems, text = bars_check(data, st, month)
        q1.problems.extend(problems)
        q1.add(text)
        problems, text = ranks_check(data, st, month)
        q4.problems.extend(problems)
        problems, text = points_check(data, st, month, "all", pg.shot())
        q4.problems.extend(problems)
        q4.add(text)
        problems, text = ranks_check(data, st, month)
        q4.add(text)

    # Q2 / Q3：月份 × 区域扫一遍
    seq2, seq3 = [], []
    for key in ("all", "城东"):
        pg.select(key)
        pg.settle()
        series = data.series(key)
        for month in (1, 6, 12, 13, 18, 24):
            pg.key_to(month)
            pg.settle()
            st = pg.state()
            want_yoy = "无数据" if month <= 12 else fmt_yoy(series[month - 1], series[month - 13])
            q2.need(st["readout"]["yoy"] == want_yoy, f"{key} {month} 月同比 {st['readout']['yoy']}，应为 {want_yoy}")
            q3.need(st["readout"]["total"] == fmt_int(series[month - 1]), f"{key} {month} 月总量 {st['readout']['total']}，应为 {fmt_int(series[month - 1])}")
            if key == "all" and month in (1, 6, 18, 24):
                seq3.append(f"{month}月 {st['readout']['total']}")
            if month in (12, 13, 24):
                seq2.append(f"{'全部' if key == 'all' else key}{month}月 {st['readout']['yoy']}")
    pg.select("all")
    pg.settle()
    q2.add("；".join(seq2))
    q3.add("总量 " + "，".join(seq3))
    # Q3：数据文件与提示框
    js_months, js_districts, js_rides = parse_rides_js(RIDES_JS.read_text(encoding="utf-8"))
    q3.need(js_months == data.months and js_districts == data.districts and js_rides == data.rides, "src/rides.js 与 CSV 不一致")
    tip_val = re.search(r"[\d,]+(?=次)", f6_tip)
    q3.need(bool(tip_val) and tip_val.group(0).replace(",", "") == str(data.rides["城东"][tip_month - 1]), "提示框数值与 CSV 不一致")
    q3.add(f"CSV {len(data.rows)} 行、rides.js 一致；提示框 {tip_val.group(0) if tip_val else '?'} 与 CSV 一致")
    return q1, q2, q3, q4


def check_a2(pg_file: Page, pg_http: Page, data: Data, hs18: dict, hs19: dict) -> Result:
    r = Result("A2", "零构建、零外链、无 console error")
    for label, pg in (("file://", pg_file), ("http://", pg_http)):
        st = pg.state()
        r.need(not pg.errors, f"{label} 控制台 error：{pg.errors[:2]}")
        r.need(not pg.failed, f"{label} 请求失败：{pg.failed[:2]}")
        ext = [u for u in pg.requests if not u.startswith(pg.base_url) and not u.startswith(("data:", "blob:", "about:"))]
        r.need(not ext, f"{label} 有对外请求：{ext[:2]}")
        r.need(st["forbidden"] == 0, f"{label} 文档里有 canvas/img/video 等元素 {st['forbidden']} 个")
        r.need(st["svgCount"] >= 2, f"{label} SVG 节点只有 {st['svgCount']} 个")
        r.need(st["scripts"] == ["src/rides.js", "src/line.js", "src/race.js", "src/timeline.js"], f"{label} 脚本清单不符：{st['scripts']}")
        r.add(f"{label} error {len(pg.errors)}，对外请求 {len(ext)}，canvas/img {st['forbidden']}，脚本 {len(st['scripts'])}")
    r.need(hs18["prog"] == 18 and hs18["readout"]["scope"] == "城东" and len(hs18["dots"]) == 18, "本地服务下拖到第 18 个月并选城东后状态不对")
    want = fmt_yoy(data.rides["城东"][17], data.rides["城东"][5])
    r.need(hs18["readout"]["yoy"] == want, f"本地服务下城东 18 月同比 {hs18['readout']['yoy']}，应为 {want}")
    r.need(hs19["prog"] == 19 and hs19["btn"] == "播放" and len(hs19["dots"]) == 19, f"本地服务下点播放后没有推进到第 19 个月（月份 {hs19['prog']}，按钮 {hs19['btn']}）")
    r.add(f"http 拖到 18 月选城东：{len(hs18['dots'])} 点、同比 {hs18['readout']['yoy']}；点播放后到 {hs19['prog']} 月")
    return r


def check_a6(ref: dict, final: dict) -> Result:
    r = Result("A6", "终态参考图与页面终态一致")
    st = final["st"]
    rs, ps = {x["key"]: x for x in ref["rows"]}, {x["key"]: x for x in st["rows"]}
    worst = 0.0
    for k, x in rs.items():
        p = ps[k]
        py = p["bar"]["y"] + p["bar"]["h"] / 2 - st["boxes"]["raceSvg"]["y"]
        for name, a, b in (("条形长度", x["w"], p["bar"]["w"]), ("泳道宽度", x["lane"], p["lane"]["w"]), ("行的位置", x["cy"], py), ("条形左端", x["x"], p["bar"]["x"] - st["boxes"]["raceSvg"]["x"])):
            worst = max(worst, abs(a - b))
            if abs(a - b) > PX_TOL:
                r.problems.append(f"{k} {name}：参考图 {a:.2f}，页面 {b:.2f}")
    pd = st["dots"]
    for i, (x, p) in enumerate(zip(ref["dots"], pd)):
        for name, a, b in (("横坐标", x["cx"], p["cx"] - st["boxes"]["lineSvg"]["x"]), ("纵坐标", x["cy"], p["cy"] - st["boxes"]["lineSvg"]["y"])):
            worst = max(worst, abs(a - b))
            if abs(a - b) > PX_TOL:
                r.problems.append(f"{i + 1} 月点位{name}：参考图 {a:.2f}，页面 {b:.2f}")
    r.need(len(ref["dots"]) == 24 and len(pd) == 24, "参考图或页面的数据点不是 24 个")
    r.add(f"参考图 {ref['size'][0]:.0f}×{ref['size'][1]:.0f}，页面 446×540；条形 4 条、点位 24 个，最大差 {worst:.2f}px")
    return r


# --------------------------------------------------------------------------- 主流程

CHECKS: dict[str, str] = {}


def register() -> None:
    for cid, title in (("V1", "同屏与不相交"), ("V2", "文字安全区与不重叠"), ("V3", "版式与动效规范"), ("V4", "色板纪律"),
                       ("F1", "播放、暂停与续播"), ("F2", "播完停住与重播"), ("F3", "速度档"), ("F4", "进度条跳段"),
                       ("F5", "区域下拉"), ("F6", "悬停提示框"), ("Q1", "条形长度"), ("Q2", "同比"),
                       ("Q3", "总量与数据完整性"), ("Q4", "名次与折线点位")):
        CHECKS[cid] = title


def start_server() -> tuple[ThreadingHTTPServer, int]:
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = partial(Quiet, directory=str(REF_DIR))
    for port in range(4173, 4184):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, port
    raise Skip("本地服务端口 4173–4183 都被占用")


def run_browser(results: dict[str, Result], spec: dict, shots: Path | None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        raise Skip(f"缺 Playwright：{e}")
    data = Data()
    url = (REF_DIR / "index.html").as_uri()
    srv, port = start_server()
    caps: dict[str, dict] = {}
    anim_samples: list[dict] = []
    tick_sample: list[dict] = []
    f6_tip_text = ""
    f6_tip_month = 18
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as e:
                raise Skip(f"Chromium 起不来：{e}")
            try:
                # 1024×768：完整状态机
                pg = open_page(browser, url, 1024, 768)
                caps["1024x768/01-initial"] = state_capture(pg, shots, "1024x768", "01-initial", spec, deep=True)
                results["F1"] = check_f1(pg, anim_samples, tick_sample)
                results["F3"] = check_f3(pg)
                results["F4"] = check_f4(pg, data)
                results["F5"] = check_f5(pg, data)
                pg.key_to(18)
                pg.settle()
                results["F6"] = check_f6(pg, data, anim_samples)
                f6_tip_text = [t for t in pg.state()["tips"] if t["host"] == "race"][0]["text"]
                f6_tip_month = pg.state()["prog"]
                pg.key_to(7)
                pg.settle()
                caps["1024x768/02-playing"] = capture_playing(pg, shots, "1024x768", "02-playing", spec)
                results["F2"] = check_f2(pg, data, anim_samples)
                pg.drag_to(24)
                pg.settle()
                caps["1024x768/04-final"] = state_capture(pg, shots, "1024x768", "04-final", spec, deep=True)
                q1, q2, q3, q4 = check_quant(pg, data, caps, f6_tip_text, f6_tip_month, spec["accent"])
                results.update({"Q1": q1, "Q2": q2, "Q3": q3, "Q4": q4})
                caps["1024x768/03-east-tip"] = capture_east_tip(pg, shots, "1024x768", "03-east-tip", spec, anim_samples)
                file_page = pg

                # 1440×900：同样的 4 个关键状态
                pg2 = open_page(browser, url, 1440, 900)
                caps["1440x900/01-initial"] = state_capture(pg2, shots, "1440x900", "01-initial", spec, deep=True)
                pg2.key_to(7)
                pg2.settle()
                caps["1440x900/02-playing"] = capture_playing(pg2, shots, "1440x900", "02-playing", spec)
                caps["1440x900/03-east-tip"] = capture_east_tip(pg2, shots, "1440x900", "03-east-tip", spec, anim_samples)
                caps["1440x900/04-final"] = capture_final(pg2, shots, "1440x900", "04-final", spec)
                pr, ms = playing_points_check(caps, spec["accent"], "1440x900")
                results["Q4"].problems.extend(pr)
                results["Q4"].measured.extend(ms)
                pg2.ctx.close()

                # 逐帧门禁（半分辨率取图，只量运动）
                gate = run_gate(browser, url, anim_samples)

                # 本地服务
                http = open_page(browser, f"http://127.0.0.1:{port}/index.html", 1024, 768, clock=False)
                hs = http.state()
                if hs["prog"] != 1 or len(hs["dots"]) != 1:
                    raise Skip("本地服务下页面初始状态不对")
                http.drag_to(18)
                http.settle()
                http.select("城东", real=True)
                http.settle()
                hs18 = http.state()
                http.click("#btn-play")
                for _ in range(100):
                    if http.state()["prog"] >= 19:
                        break
                    time.sleep(0.1)
                http.click("#btn-play")
                http.settle()
                results["A2"] = check_a2(file_page, http, data, hs18, http.state())
                http.ctx.close()

                # 终态参考图
                ref_page = open_page(browser, SVG_REF.as_uri(), 1024, 768, clock=False)
                ref = ref_page.page.evaluate(REF_JS)
                ref_page.ctx.close()
                results["A6"] = check_a6(ref, caps["1024x768/04-final"])
            finally:
                browser.close()
    finally:
        srv.shutdown()
        srv.server_close()

    caps = {k: caps[k] for k in sorted(caps)}
    results["V1"] = check_v1(caps)
    results["V2"] = check_v2(caps)
    results["V3"] = check_v3(caps, gate, anim_samples, tick_sample, data, spec)
    results["V4"] = check_v4(caps)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="11669 判定脚本")
    ap.add_argument("--shots", type=Path, default=None, help="保存关键状态截图的目录")
    ap.add_argument("--siblings", type=Path, default=None, help="同批其他单的交付目录（跨单比对）")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except Exception:
            pass
    register()
    print(HEADER)
    print(HEADER, file=sys.stderr)      # stderr 也打一行表头：`2>` 的文件凭这一行被认出来
    sys.stdout.flush()
    sys.stderr.flush()
    results: dict[str, Result] = {}
    try:
        data = Data()
        spec = parse_spec()
        if "tick_ms" in spec:           # 播放节奏以需求原文为准
            globals()["TICK_MS"] = spec["tick_ms"]
        ignore = output_targets()        # 判定脚本自己的输出文件不计入仓库清单
        results["A1"] = check_a1(data, ignore)
        results["A3"] = check_a3(data)
        if not results["A3"].ok:
            raise SystemExit(emit(results, fatal="需求条目或 rubric 少一条，中止"))
        results["A4"] = check_a4(data, ignore)
        results["A5"] = check_a5(data, args.siblings)
        if args.shots is not None:
            args.shots.mkdir(parents=True, exist_ok=True)
        run_browser(results, spec, args.shots)
    except Skip as e:
        emit(results)                      # 已算出的静态判据先打出来，再报 SKIP
        print(f"SKIP {e}")
        return 2
    return emit(results)


ORDER = ["A1", "A2", "A3", "A4", "A5", "A6", "V1", "V2", "V3", "V4", "F1", "F2", "F3", "F4", "F5", "F6", "Q1", "Q2", "Q3", "Q4"]


def emit(results: dict[str, Result], fatal: str | None = None) -> int:
    for cid in ORDER:
        r = results.get(cid)
        if r is None:
            continue
        head = "PASS" if r.ok else "FAIL"
        print(f"{head} {r.id} {r.title} | 实测: {'；'.join(r.measured)}")
        for p in r.problems[:6]:
            print(f"     - {p}")
        if len(r.problems) > 6:
            print(f"     - …… 另有 {len(r.problems) - 6} 条")
    if fatal:
        print(f"中止：{fatal}")
    ok = sum(1 for r in results.values() if r.ok)
    print(f"合计: {len(results)} 项，PASS {ok}，FAIL {len(results) - ok}")
    return 1 if (fatal or ok != len(results)) else 0


if __name__ == "__main__":
    sys.exit(main())
