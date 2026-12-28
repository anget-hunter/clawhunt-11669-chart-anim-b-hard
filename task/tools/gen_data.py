# -*- coding: utf-8 -*-
"""生成这一单的三个数据文件（零依赖，只用标准库）。

写出：
  02-inputs/bike_monthly.csv        24 个月 × 4 个区域 = 96 行，列名 month,district,rides
  03-reference/src/rides.js         页面读数的唯一数据来源（由上面的 CSV 读回后写出）
  02-inputs/参考图-终态.svg          1024×768 视口下播完终态的参考图

用法（仓库根目录或 task/ 目录里都能跑，路径按脚本自身位置解析）：
  python task/tools/gen_data.py
  python tools/gen_data.py

数据是自拟的合成数据，不是任何真实城市的骑行数据。
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parents[1]
CSV_PATH = TASK_DIR / "02-inputs" / "bike_monthly.csv"
RIDES_PATH = TASK_DIR / "03-reference" / "src" / "rides.js"
SVG_PATH = TASK_DIR / "02-inputs" / "参考图-终态.svg"

CITY = "青苇洲市"
MONTHS = [f"{y}-{m:02d}" for y in (2024, 2025) for m in range(1, 13)]
DISTRICTS = ["城东", "河西", "大学城", "老港区"]

# 96 行写死在这里：每个区域 24 个月的 rides（次），顺序与 MONTHS 一致。
RIDES = {
    "城东": [
        256500, 239200, 355100, 405500, 442900, 400100, 354200, 244200,
        426500, 460800, 372200, 291800, 284100, 220000, 430200, 497300,
        554200, 508700, 448500, 432200, 559400, 590700, 490500, 380900,
    ],
    "河西": [
        204400, 195300, 276900, 325800, 347400, 322800, 277000, 269200,
        343400, 357900, 295500, 228700, 228500, 215000, 314200, 363800,
        394900, 237900, 198900, 193800, 253800, 328300, 283000, 232100,
    ],
    "大学城": [
        128500, 117700, 279200, 327900, 347500, 320300, 161100, 150100,
        337800, 352400, 292700, 224100, 132700, 120500, 294200, 338900,
        366100, 334000, 171100, 156400, 359800, 378600, 309500, 243300,
    ],
    "老港区": [
        111100, 102000, 166200, 191500, 207500, 189100, 204700, 204000,
        203500, 244500, 176800, 137100, 124200, 117300, 187300, 222000,
        239600, 223100, 237800, 245100, 241700, 298400, 215200, 167600,
    ],
}

# ---- 版式常量（与 03-reference/assets/theme.css、src/line.js、src/race.js 一致）----
VIEW_W, VIEW_H = 1024, 768
PAD_X, PAD_Y, GAP, COL_GAP = 24, 20, 14, 16
HEADER_H, CONTROLS_H = 52, 44
PANEL_BORDER, PANEL_PAD_X, PANEL_PAD_TOP, PANEL_PAD_BOTTOM = 1, 16, 14, 16
CAPTION_H, CAPTION_GAP = 22, 10

RACE = {"pad": 14, "gutter": 80, "value_col": 72, "tail": 6, "bar_min": 24, "bar_max": 52, "bar_ratio": 0.42}
LINE = {"left": 46, "right": 16, "top": 16, "bottom": 34, "label_gap": 8, "x_label_dy": 22}

INK = "#26211C"
INK2 = "#6B5F52"
PAPER = "#F5EDE0"
CARD = "#FFFBF4"
LANE = "#F1E7D6"
TRACK = "#E2D5BF"
GRID = "#E9DFCE"
RULE = "#D9CBB5"
ACCENT = "#C2410C"
AREA = "#EFE9DF"
FONT = "'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif"


def fmt_int(n: int) -> str:
    return f"{n:,}"


def fmt_yoy(cur: int, prev: int) -> str:
    tenths = math.floor((cur / prev - 1) * 1000 + 0.5)  # 与页面同一取整：十分位四舍五入
    sign = "-" if tenths < 0 else "+"
    tenths = abs(tenths)
    return f"{sign}{tenths // 10}.{tenths % 10}%"


def nice_scale(max_value: int) -> tuple[int, int]:
    """返回 (刻度步长, 轴上限)。与 src/line.js 的 niceScale 同一算法（以万为单位取整）。"""
    top = max_value / 10000 * 1.06
    raw = top / 5
    mag = 10 ** math.floor(math.log10(raw))
    for c in (1, 1.5, 2, 2.5, 3, 4, 5, 7.5):
        if c * mag >= raw:
            step = c * mag
            break
    step_i = round(step * 10000)
    y_max = step_i * math.ceil(top / step)
    return step_i, y_max


def fmt_tick(v: int) -> str:
    if v == 0:
        return "0"
    wan = v / 10000
    return f"{wan:.0f}万" if abs(wan - round(wan)) < 1e-9 else f"{wan:.1f}万"


def write_csv() -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["month", "district", "rides"])
        for i, month in enumerate(MONTHS):
            for d in DISTRICTS:
                w.writerow([month, d, RIDES[d][i]])


def read_csv() -> tuple[list[str], list[str], dict[str, list[int]]]:
    months: list[str] = []
    districts: list[str] = []
    rides: dict[str, list[int]] = {}
    with CSV_PATH.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            m, d, v = row["month"], row["district"], int(row["rides"])
            if m not in months:
                months.append(m)
            if d not in districts:
                districts.append(d)
                rides[d] = []
            rides[d].append(v)
    if len(months) * len(districts) != 96:
        raise SystemExit(f"CSV 行数不对：{len(months)} 月 × {len(districts)} 区")
    return months, districts, rides


def write_rides_js(months: list[str], districts: list[str], rides: dict[str, list[int]]) -> None:
    RIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "/* 由 tools/gen_data.py 依据 02-inputs/bike_monthly.csv 生成，请勿手改。 */",
        "window.RIDES = {",
        "  months: [" + ", ".join(f'"{m}"' for m in months) + "],",
        "  districts: [" + ", ".join(f'"{d}"' for d in districts) + "],",
        "  rides: {",
    ]
    for i, d in enumerate(districts):
        tail = "," if i < len(districts) - 1 else ""
        lines.append(f'    "{d}": [' + ", ".join(str(v) for v in rides[d]) + f"]{tail}")
    lines += ["  }", "};", ""]
    RIDES_PATH.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def chart_box(panel_x: int) -> tuple[int, int, int, int]:
    panel_w = (VIEW_W - 2 * PAD_X - COL_GAP) // 2
    panel_h = VIEW_H - (PAD_Y + HEADER_H + GAP + CONTROLS_H + GAP) - PAD_Y
    svg_w = panel_w - 2 * PANEL_BORDER - 2 * PANEL_PAD_X
    svg_h = panel_h - 2 * PANEL_BORDER - PANEL_PAD_TOP - PANEL_PAD_BOTTOM - CAPTION_H - CAPTION_GAP
    svg_x = panel_x + PANEL_BORDER + PANEL_PAD_X
    svg_y = PAD_Y + HEADER_H + GAP + CONTROLS_H + GAP + PANEL_BORDER + PANEL_PAD_TOP + CAPTION_H + CAPTION_GAP
    return svg_x, svg_y, svg_w, svg_h


def race_svg(x: int, y: int, w: int, h: int, districts: list[str], rides: dict[str, list[int]], last: int) -> str:
    vals = {d: rides[d][last] for d in districts}
    top = max(vals.values())
    order = sorted(districts, key=lambda d: -vals[d])
    rank = {d: order.index(d) + 1 for d in districts}
    bar_x = RACE["gutter"]
    bar_w = w - RACE["gutter"] - RACE["value_col"] - RACE["tail"]
    plot_top, plot_bottom = RACE["pad"], h - RACE["pad"]
    pitch = (plot_bottom - plot_top) / len(districts)
    bar_h = max(RACE["bar_min"], min(RACE["bar_max"], pitch * RACE["bar_ratio"]))

    def row_y(r: int) -> float:
        return plot_top + pitch * (r - 1) + pitch / 2

    out = [f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" id="race" overflow="visible">']
    out.append(f'<line class="axis-base" x1="{bar_x}" y1="{plot_top}" x2="{bar_x}" y2="{plot_bottom}" stroke="{RULE}" stroke-width="1"/>')
    out.append('<g class="rows">')
    for d in districts:
        cy = row_y(rank[d])
        bw = vals[d] / top * bar_w
        out.append(f'<g class="row" data-district="{esc(d)}" transform="translate(0,{cy:.3f})">')
        out.append(f'<rect class="row__lane" x="{bar_x}" y="{-bar_h / 2:.3f}" width="{bar_w}" height="{bar_h:.3f}" rx="3" fill="{LANE}"/>')
        out.append(f'<rect class="row__bar" x="{bar_x}" y="{-bar_h / 2:.3f}" width="{bw:.3f}" height="{bar_h:.3f}" rx="3" fill="{INK}"/>')
        out.append(f'<circle class="row__badge" cx="14" cy="0" r="9" fill="none" stroke="{RULE}" stroke-width="1"/>')
        out.append(f'<text class="row__rank" x="14" y="0" text-anchor="middle" dominant-baseline="central" font-size="12" fill="{INK2}">{rank[d]}</text>')
        out.append(f'<text class="row__name" x="30" y="0" dominant-baseline="central" font-size="14" fill="{INK}">{esc(d)}</text>')
        out.append(f'<text class="row__value" x="{bar_x + bar_w + 10}" y="0" dominant-baseline="central" font-size="14" fill="{INK}">{fmt_int(vals[d])}</text>')
        out.append("</g>")
    out.append("</g></svg>")
    return "\n".join(out)


def line_svg(x: int, y: int, w: int, h: int, months: list[str], series: list[int], last: int) -> str:
    left, right = LINE["left"], w - LINE["right"]
    top, bottom = LINE["top"], h - LINE["bottom"]
    step, y_max = nice_scale(max(series))
    n = len(series)

    def px(i: int) -> float:
        return left + i * (right - left) / (n - 1)

    def py(v: float) -> float:
        return bottom - v / y_max * (bottom - top)

    out = [f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" id="line" overflow="visible">']
    out.append('<g class="layer-grid">')
    ticks = list(range(0, y_max + 1, step))
    for v in ticks:
        yy = py(v)
        cls = "axis-x" if v == 0 else "gridline"
        color = RULE if v == 0 else GRID
        out.append(f'<line class="{cls}" data-value="{v}" x1="{left}" y1="{yy:.3f}" x2="{right}" y2="{yy:.3f}" stroke="{color}" stroke-width="1"/>')
        out.append(f'<text class="ytick" x="{left - LINE["label_gap"]}" y="{yy:.3f}" text-anchor="end" dominant-baseline="central" font-size="12" fill="{INK2}">{fmt_tick(v)}</text>')
    out.append("</g>")
    out.append('<g class="layer-axis-x">')
    for i in range(0, n, 3):
        label = months[i] if i % 12 == 0 else months[i][5:]
        out.append(f'<text class="xtick" x="{px(i):.3f}" y="{bottom + LINE["x_label_dy"]}" text-anchor="middle" font-size="12" fill="{INK2}">{label}</text>')
    out.append("</g>")
    pts = " ".join(f"{px(i):.3f},{py(v):.3f}" for i, v in enumerate(series))
    out.append(f'<path class="area" d="M{pts} L{right},{bottom} L{left},{bottom} Z" fill="{AREA}"/>')
    out.append(f'<path class="line" d="M{pts}" fill="none" stroke="{INK}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    out.append(f'<line class="cursor" x1="{px(last):.3f}" y1="{top}" x2="{px(last):.3f}" y2="{bottom}" stroke="{ACCENT}" stroke-width="1"/>')
    out.append('<g class="layer-points">')
    for i, v in enumerate(series):
        r = 5.5 if i == last else 3.5
        fill = ACCENT if i == last else INK
        out.append(f'<g class="pt" data-month="{i + 1}"><circle class="pt__dot" cx="{px(i):.3f}" cy="{py(v):.3f}" r="{r}" fill="{fill}" stroke="{CARD}" stroke-width="2"/></g>')
    out.append("</g></svg>")
    return "\n".join(out)


def write_reference_svg(months: list[str], districts: list[str], rides: dict[str, list[int]]) -> None:
    last = len(months) - 1
    totals = [sum(rides[d][i] for d in districts) for i in range(len(months))]
    step, y_max = nice_scale(max(totals))
    panel_w = (VIEW_W - 2 * PAD_X - COL_GAP) // 2
    panel_h = VIEW_H - (PAD_Y + HEADER_H + GAP + CONTROLS_H + GAP) - PAD_Y
    charts_y = PAD_Y + HEADER_H + GAP + CONTROLS_H + GAP
    rx, ry, rw, rh = chart_box(PAD_X)
    lx, ly, lw, lh = chart_box(PAD_X + panel_w + COL_GAP)
    yoy = fmt_yoy(totals[last], totals[last - 12])
    rank1 = max(districts, key=lambda d: rides[d][last])

    def panel(px: int, title: str, note: str) -> str:
        return (
            f'<rect x="{px}" y="{charts_y}" width="{panel_w}" height="{panel_h}" rx="10" fill="{CARD}" stroke="{RULE}" stroke-width="1"/>'
            f'<text x="{px + PANEL_BORDER + PANEL_PAD_X}" y="{charts_y + PANEL_BORDER + PANEL_PAD_TOP + 16}" font-size="16" font-weight="600" fill="{INK}">{esc(title)}</text>'
            f'<text x="{px + panel_w - PANEL_BORDER - PANEL_PAD_X}" y="{charts_y + PANEL_BORDER + PANEL_PAD_TOP + 16}" text-anchor="end" font-size="12" fill="{INK2}">{esc(note)}</text>'
        )

    cells = [("月份", months[last], ""), ("范围", "全部区域", ""), ("总量", fmt_int(totals[last]), "次"), ("同比", yoy, "")]
    cell_x = [483, 617, 753, 920]
    readout = []
    for k, ((label, value, unit), cx) in enumerate(zip(cells, cell_x)):
        if k:
            readout.append(f'<line x1="{cx - 20}" y1="{PAD_Y + 2}" x2="{cx - 20}" y2="{PAD_Y + 50}" stroke="{RULE}" stroke-width="1"/>')
        readout.append(f'<text x="{cx}" y="{PAD_Y + 14}" font-size="12" fill="{INK2}">{label}</text>')
        readout.append(f'<text x="{cx}" y="{PAD_Y + 44}" font-size="24" font-weight="700" style="font-variant-numeric: tabular-nums" fill="{INK}">{esc(value)}</text>')
        if unit:
            width = 15.9 * sum(c.isdigit() for c in value) + 7 * value.count(",")
            readout.append(f'<text x="{cx + width + 6:.1f}" y="{PAD_Y + 44}" font-size="12" fill="{INK2}">{unit}</text>')

    cy = PAD_Y + HEADER_H + GAP
    controls = [
        f'<rect x="{PAD_X}" y="{cy}" width="84" height="{CONTROLS_H}" rx="8" fill="{ACCENT}"/>',
        f'<text x="{PAD_X + 42}" y="{cy + CONTROLS_H / 2}" text-anchor="middle" dominant-baseline="central" font-size="14" font-weight="700" fill="{CARD}">重播</text>',
        f'<rect x="{PAD_X + 96}" y="{cy + 19}" width="558" height="6" rx="3" fill="{TRACK}"/>',
        f'<rect x="{PAD_X + 96}" y="{cy + 19}" width="558" height="6" rx="3" fill="{ACCENT}"/>',
        f'<circle cx="{PAD_X + 96 + 558 - 9}" cy="{cy + 22}" r="9" fill="{ACCENT}" stroke="{CARD}" stroke-width="2"/>',
    ]
    for k, label in enumerate(("1×", "2×", "4×")):
        bx = 690 + k * 46
        fill = INK if k == 0 else "none"
        tfill = CARD if k == 0 else INK
        controls.append(f'<rect x="{bx}" y="{cy + 4}" width="42" height="36" rx="8" fill="{fill}" stroke="{RULE}" stroke-width="1"/>')
        controls.append(f'<text x="{bx + 21}" y="{cy + 22}" text-anchor="middle" dominant-baseline="central" font-size="14" font-weight="600" fill="{tfill}">{label}</text>')
    controls.append(f'<text x="834" y="{cy + 22}" dominant-baseline="central" font-size="12" fill="{INK2}">区域</text>')
    controls.append(f'<rect x="868" y="{cy}" width="132" height="{CONTROLS_H}" rx="8" fill="{CARD}" stroke="{RULE}" stroke-width="1"/>')
    controls.append(f'<text x="882" y="{cy + 22}" dominant-baseline="central" font-size="14" fill="{INK}">全部区域</text>')
    controls.append(f'<path d="M976 {cy + 19} l5 5 l5 -5" fill="none" stroke="{INK2}" stroke-width="2"/>')

    svg = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{VIEW_W}" height="{VIEW_H}" viewBox="0 0 {VIEW_W} {VIEW_H}" font-family="{FONT}">',
        f'<title>{CITY}共享单车月度骑行量 · 播完终态参考图（{months[last]}）</title>',
        f'<rect width="{VIEW_W}" height="{VIEW_H}" fill="{PAPER}"/>',
        f'<text x="{PAD_X}" y="{PAD_Y + 24}" font-size="24" font-weight="700" fill="{INK}">{CITY}共享单车月度骑行量</text>',
        f'<text x="{PAD_X}" y="{PAD_Y + 46}" font-size="12" fill="{INK2}">{months[0]} 至 {months[last]} · 四个区域 · 合成数据</text>',
        *readout,
        *controls,
        panel(PAD_X, "区域竞速", f"{months[last]} · 榜首 {rank1}"),
        panel(PAD_X + panel_w + COL_GAP, "月度走势", "全部区域合计"),
        race_svg(rx, ry, rw, rh, districts, rides, last),
        line_svg(lx, ly, lw, lh, months, totals, last),
        "</svg>",
        "",
    ]
    SVG_PATH.write_text("\n".join(svg), encoding="utf-8", newline="\n")


def main() -> None:
    write_csv()
    months, districts, rides = read_csv()
    write_rides_js(months, districts, rides)
    write_reference_svg(months, districts, rides)
    flat = [v for d in districts for v in rides[d]]
    print(f"写出 {CSV_PATH.relative_to(TASK_DIR).as_posix()}：{len(months) * len(districts)} 行，"
          f"rides {min(flat)}–{max(flat)}")
    print(f"写出 {RIDES_PATH.relative_to(TASK_DIR).as_posix()}、{SVG_PATH.relative_to(TASK_DIR).as_posix()}")


if __name__ == "__main__":
    main()
