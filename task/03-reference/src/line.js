/* 折线图：折线沿时间线生长，数据点逐月出现。原生 SVG DOM + Web Animations API。 */
(function (root) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';

  var LAYOUT = {
    left: 46,        // 左侧留给纵轴刻度
    right: 16,
    top: 16,
    bottom: 34,      // 底部留给月份刻度
    labelGap: 8,
    xLabelDy: 22,
    dotR: 3.5,
    curR: 5.5,
    hitR: 9,
    markSize: 72,
    markDy: 80
  };

  function svgEl(name, attrs, parent) {
    var el = document.createElementNS(NS, name);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k)) el.setAttribute(k, attrs[k]);
      }
    }
    if (parent) parent.appendChild(el);
    return el;
  }

  function fmtInt(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  /* 刻度：与 tools/gen_data.py 的 nice_scale 同一算法，以「万」为单位取整 */
  function niceScale(maxValue) {
    var top = maxValue / 10000 * 1.06;
    var raw = top / 5;
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var cands = [1, 1.5, 2, 2.5, 3, 4, 5, 7.5];
    var stepWan = cands[cands.length - 1] * mag;
    for (var i = 0; i < cands.length; i++) {
      if (cands[i] * mag >= raw) { stepWan = cands[i] * mag; break; }
    }
    var maxWan = stepWan * Math.ceil(top / stepWan);
    return { step: Math.round(stepWan * 10000), max: Math.round(maxWan * 10000) };
  }

  function fmtTick(v) {
    if (v === 0) return '0';
    var wan = v / 10000;
    return Math.abs(wan - Math.round(wan)) < 1e-9 ? Math.round(wan) + '万' : wan.toFixed(1) + '万';
  }

  function LineChart(host, data, motion, hooks) {
    this.host = host;
    this.data = data;
    this.motion = motion;
    this.hooks = hooks || {};
    this.key = 'all';
    this.month = 1;

    this.svg = svgEl('svg', { 'class': 'chart__svg', role: 'img', 'aria-label': '月度骑行量折线图' }, host);
    var clip = svgEl('clipPath', { id: 'line-reveal' }, svgEl('defs', null, this.svg));
    this.reveal = svgEl('rect', { 'class': 'reveal' }, clip);
    this.cursor = svgEl('line', { 'class': 'cursor' }, this.svg);   // 游标放在折线与数据点下层，不挡悬停
    this.layer = svgEl('g', { 'class': 'line-layer' }, this.svg);
    this.grid = svgEl('g', { 'class': 'layer-grid' }, this.layer);
    this.xAxis = svgEl('g', { 'class': 'layer-axis-x' }, this.layer);
    this.marks = svgEl('g', { 'class': 'layer-marks' }, this.layer);
    this.seriesG = svgEl('g', { 'class': 'layer-series', 'clip-path': 'url(#line-reveal)' }, this.layer);
    this.area = svgEl('path', { 'class': 'area' }, this.seriesG);
    this.line = svgEl('path', { 'class': 'line' }, this.seriesG);
    this.points = svgEl('g', { 'class': 'layer-points' }, this.layer);
    this.dots = [];
    this.marks2 = [];

    this.layout();
  }

  LineChart.prototype.valuesOf = function () {
    var d = this.data;
    if (this.key !== 'all') return d.rides[this.key];
    return d.months.map(function (_, i) {
      return d.districts.reduce(function (s, k) { return s + d.rides[k][i]; }, 0);
    });
  };

  LineChart.prototype.x = function (i) {
    return this.left + i * (this.right - this.left) / (this.data.months.length - 1);
  };

  LineChart.prototype.y = function (v) {
    return this.bottom - v / this.yMax * (this.bottom - this.top);
  };

  LineChart.prototype.plotBox = function () {
    return { left: this.left, top: this.top, right: this.right, bottom: this.bottom };
  };

  LineChart.prototype.layout = function () {
    var w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.w = w;
    this.h = h;
    this.svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    this.left = LAYOUT.left;
    this.right = w - LAYOUT.right;
    this.top = LAYOUT.top;
    this.bottom = h - LAYOUT.bottom;
    this.reveal.setAttribute('x', this.left);
    this.reveal.setAttribute('y', this.top - 8);
    this.reveal.setAttribute('width', this.right - this.left);
    this.reveal.setAttribute('height', this.bottom - this.top + 8);
    this.cursor.setAttribute('x1', 0);
    this.cursor.setAttribute('x2', 0);
    this.cursor.setAttribute('y1', this.top);
    this.cursor.setAttribute('y2', this.bottom);
    this.render(false);
  };

  /* 按当前区域重画整层：网格、刻度、折线、数据点、年份水印 */
  LineChart.prototype.render = function (animate) {
    var self = this;
    var values = this.valuesOf();
    var n = values.length;
    var months = this.data.months;
    var sc = niceScale(Math.max.apply(null, values));
    var i, v;

    this.step = sc.step;
    this.yMax = sc.max;

    this.grid.textContent = '';
    for (v = 0; v <= this.yMax; v += this.step) {
      var yy = this.y(v);
      svgEl('line', {
        'class': v === 0 ? 'axis-x' : 'gridline',
        'data-value': v,
        x1: this.left, y1: yy, x2: this.right, y2: yy
      }, this.grid);
      var lab = svgEl('text', { 'class': 'ytick', x: this.left - LAYOUT.labelGap, y: yy, 'text-anchor': 'end' }, this.grid);
      lab.textContent = fmtTick(v);
    }

    this.xAxis.textContent = '';
    for (i = 0; i < n; i += 3) {
      var xt = svgEl('text', { 'class': 'xtick', x: this.x(i), y: this.bottom + LAYOUT.xLabelDy, 'text-anchor': 'middle' }, this.xAxis);
      xt.textContent = i % 12 === 0 ? months[i] : months[i].slice(5);
    }

    this.marks.textContent = '';
    this.marks2 = [];
    for (i = 0; i < 2; i++) {
      var wm = svgEl('text', {
        'class': 'watermark', 'aria-hidden': 'true', 'data-bleed': '',
        x: this.left + 14, y: this.top + LAYOUT.markDy
      }, this.marks);
      wm.textContent = months[i * 12].slice(0, 4);
      this.marks2.push(wm);
    }

    var d = '';
    for (i = 0; i < n; i++) {
      d += (i ? ' L' : 'M') + this.x(i).toFixed(3) + ' ' + this.y(values[i]).toFixed(3);
    }
    this.line.setAttribute('d', d);
    this.area.setAttribute('d', d + ' L' + this.right + ' ' + this.bottom + ' L' + this.left + ' ' + this.bottom + ' Z');

    this.points.textContent = '';
    this.dots = [];
    for (i = 0; i < n; i++) {
      (function (idx) {
        var g = svgEl('g', { 'class': 'pt', 'data-month': idx + 1 }, self.points);
        var hit = svgEl('circle', { 'class': 'pt__hit', cx: self.x(idx), cy: self.y(values[idx]), r: 0 }, g);
        var dot = svgEl('circle', { 'class': 'pt__dot', cx: self.x(idx), cy: self.y(values[idx]), r: 0 }, g);
        g.addEventListener('mouseenter', function () { if (self.hooks.onPoint) self.hooks.onPoint(idx); });
        g.addEventListener('mouseleave', function () { if (self.hooks.onLeave) self.hooks.onLeave(); });
        self.dots.push({ el: g, hit: hit, dot: dot });
      })(i);
    }

    this.layer.setAttribute('class', 'line-layer' + (this.key !== 'all' ? ' is-selected' : ''));
    this.sync(false);
    if (animate) this.motion.fade(this.layer, 160);
  };

  /* 把折线、数据点、游标、水印对齐到当前月份 */
  LineChart.prototype.sync = function (animate, ms) {
    var m = this.month, n = this.dots.length, i, k = 0;
    var cx = this.x(m - 1);
    var f = (cx - this.left) / (this.right - this.left);
    if (animate) {
      this.motion.scaleX(this.reveal, f, ms, 0);
      this.motion.translateX(this.cursor, cx, ms, 0);
    } else {
      this.reveal.style.transform = 'scaleX(' + f + ')';
      this.cursor.style.transform = 'translateX(' + cx + 'px)';
    }
    for (i = 0; i < n; i++) {
      var g = this.dots[i], dot = g.dot, hit = g.hit;
      if (i + 1 <= m) {
        var cur = i + 1 === m;
        var was = dot.getAttribute('r') !== '0';
        dot.setAttribute('r', cur ? LAYOUT.curR : LAYOUT.dotR);
        hit.setAttribute('r', LAYOUT.hitR);
        g.el.setAttribute('class', 'pt' + (cur ? ' is-current' : ''));
        if (animate && !was) this.motion.pop(dot, 200, Math.min(70, 30 + (k++) * 8));
      } else {
        dot.setAttribute('r', 0);
        hit.setAttribute('r', 0);
        g.el.setAttribute('class', 'pt');
      }
    }
    var year = m <= 12 ? 0 : 1;
    for (i = 0; i < this.marks2.length; i++) {
      var target = i === year ? 1 : 0;
      if (animate) this.motion.opacity(this.marks2[i], target, 160, 0);
      else this.marks2[i].style.opacity = target;
    }
  };

  LineChart.prototype.setMonth = function (month, animate, ms) {
    this.month = month;
    this.sync(animate, ms);
  };

  LineChart.prototype.setKey = function (key, animate) {
    this.key = key;
    this.render(animate);
  };

  LineChart.prototype.pointAnchor = function (i) {
    return { x: this.x(i), y: this.y(this.valuesOf()[i]) };
  };

  LineChart.prototype.currentDot = function () {
    return this.dots[this.month - 1].dot;
  };

  root.LineChart = LineChart;
  root.RideFmt = { int: fmtInt, tick: fmtTick };
})(window);
