# 参考成品 · 青苇洲市共享单车月度骑行量

零构建的 SVG 动画页：24 个月的折线沿时间线生长，四个区域的条形竞速随月份换位。

## 启动

双击 `index.html`。或者起一个本地静态服务：

    python -m http.server 4173 --directory task/03-reference
    python -m http.server 4173 --directory 03-reference

第一条在仓库根目录执行，第二条在 `task/` 目录里执行。端口被占用时换一个端口。

## 文件

| 文件 | 作用 |
|---|---|
| `index.html` | 页面骨架 |
| `assets/theme.css` | 版式规范的全部取值 |
| `src/rides.js` | 数据，由 `tools/gen_data.py` 从 `02-inputs/bike_monthly.csv` 写出 |
| `src/line.js` | 折线图 |
| `src/race.js` | 条形竞速 |
| `src/timeline.js` | 播放控制、读数条、悬停提示框 |

## 重新生成数据

    python task/tools/gen_data.py

（在 `task/` 目录里执行时写成 `python tools/gen_data.py`。）脚本会重写 `02-inputs/bike_monthly.csv`、`03-reference/src/rides.js` 和 `02-inputs/参考图-终态.svg`。

## 判定

    python task/04-rubric/check.py

（在 `task/` 目录里执行时写成 `python 04-rubric/check.py`。）需要 Python 3 和 Playwright（`pip install playwright` 后 `playwright install chromium`）。全部判据通过时退出码为 0，有判据不通过时退出码为 1，缺 Playwright 或页面打不开时退出码为 2 并打印 SKIP。

输出可以重定向到仓库根目录（例如 `python task/04-rubric/check.py > out.txt`），判定脚本会忽略自己的输出文件；但不要把别的文件放进仓库。

## 说明

- 图形全部是 SVG 节点，没有 canvas、位图和视频。
- 不引第三方运行时库，页面不发对外请求，字体取系统自带。
- 不含视频导出和移动端适配。
