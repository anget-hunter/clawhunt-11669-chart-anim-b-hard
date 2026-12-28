/* 条形竞速：四个区域按当月骑行量排名，条形长度随月份变化，名次变化时整行换位。
   原生 SVG DOM + Web Animations API。 */
(function (root) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';

  var LAYOUT = {
    pad: 14,
    gutter: 80,      // 左侧：名次徽标 + 区域名
    valueCol: 72,    // 右侧：数值列
    tail: 6,
    barMin: 24,
    barMax: 52,
    barRatio: 0.42,
    stagger: [0, 18, 40, 70]   // 按名次错峰，越靠后越晚起步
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

  function RaceChart(host, data, motion, hooks) {
    var self = this;
    this.host = host;
    this.data = data;
    this.motion = motion;
    this.hooks = hooks || {};
    this.key = 'all';
    this.month = 1;

    this.svg = svgEl('svg', { 'class': 'chart__svg', role: 'img', 'aria-label': '区域条形竞速图' }, host);
    this.base = svgEl('line', { 'class': 'axis-base' }, this.svg);
    var rowsG = svgEl('g', { 'class': 'rows' }, this.svg);
    this.rows = data.districts.map(function (d) {
      var g = svgEl('g', { 'class': 'row', 'data-district': d }, rowsG);
      var row = {
        key: d,
        el: g,
        lane: svgEl('rect', { 'class': 'row__lane' }, g),
        bar: svgEl('rect', { 'class': 'row__bar' }, g),
        badge: svgEl('circle', { 'class': 'row__badge', cx: 14, cy: 0, r: 9 }, g),
        rank: svgEl('text', { 'class': 'row__rank', x: 14, 'text-anchor': 'middle' }, g),
        name: svgEl('text', { 'class': 'row__name', x: 30 }, g),
        value: svgEl('text', { 'class': 'row__value' }, g),
        w: 0, y: 0, rankNow: 1, valueNow: 0
      };
      row.name.textContent = d;
      g.addEventListener('mouseenter', function () { if (self.hooks.onBar) self.hooks.onBar(d); });
      g.addEventListener('mouseleave', function () { if (self.hooks.onLeave) self.hooks.onLeave(); });
      return row;
    });

    this.layout();
  }

  RaceChart.prototype.rowY = function (rank) {
    return this.plotTop + this.pitch * (rank - 1) + this.pitch / 2;
  };

  RaceChart.prototype.plotBox = function () {
    return { left: this.barX, top: this.plotTop, right: this.barX + this.barW, bottom: this.plotBottom };
  };

  RaceChart.prototype.layout = function () {
    var w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.w = w;
    this.h = h;
    this.svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    this.barX = LAYOUT.gutter;
    this.barW = w - LAYOUT.gutter - LAYOUT.valueCol - LAYOUT.tail;   // 绘图区宽度
    this.plotTop = LAYOUT.pad;
    this.plotBottom = h - LAYOUT.pad;
    this.pitch = (this.plotBottom - this.plotTop) / this.rows.length;
    this.barH = Math.max(LAYOUT.barMin, Math.min(LAYOUT.barMax, this.pitch * LAYOUT.barRatio));

    this.base.setAttribute('x1', this.barX);
    this.base.setAttribute('x2', this.barX);
    this.base.setAttribute('y1', this.plotTop);
    this.base.setAttribute('y2', this.plotBottom);

    this.rows.forEach(function (row) {
      var y = -this.barH / 2;
      [row.lane, row.bar].forEach(function (r) {
        r.setAttribute('x', this.barX);
        r.setAttribute('y', y);
        r.setAttribute('height', this.barH);
        r.setAttribute('rx', 3);
      }, this);
      row.lane.setAttribute('width', this.barW);
      row.value.setAttribute('x', this.barX + this.barW + 10);
    }, this);

    this.sync(false, 0);
  };

  /* 当月名次：按 rides 降序；并列时按数据文件里的区域顺序 */
  RaceChart.prototype.ranks = function (month) {
    var rides = this.data.rides, ds = this.data.districts, i = month - 1;
    var vals = ds.map(function (d) { return rides[d][i]; });
    var order = ds.map(function (_, k) { return k; }).sort(function (a, b) {
      return vals[b] - vals[a] || a - b;
    });
    var rankOf = [];
    order.forEach(function (idx, r) { rankOf[idx] = r + 1; });
    return { vals: vals, rankOf: rankOf, top: Math.max.apply(null, vals) };
  };

  RaceChart.prototype.sync = function (animate, ms) {
    var self = this;
    var r = this.ranks(this.month);
    this.rows.forEach(function (row, i) {
      var rank = r.rankOf[i];
      var w = r.vals[i] / r.top * self.barW;
      var y = self.rowY(rank);
      var delay = LAYOUT.stagger[Math.min(rank - 1, LAYOUT.stagger.length - 1)];
      var moved = row.y !== y;
      row.w = w;
      row.y = y;
      row.rankNow = rank;
      row.valueNow = r.vals[i];
      row.rank.textContent = String(rank);
      row.value.textContent = root.RideFmt.int(r.vals[i]);
      if (animate) {
        self.motion.width(row.bar, w, ms, delay);
        if (moved) {
          self.motion.translateY(row.el, y, ms, delay);
          // 换位时两行会交叉经过同一高度：交叉途中把标签压暗，避免两行文字硬叠
          self.motion.giveWay([row.rank, row.name, row.value], ms, delay);
        }
      } else {
        row.bar.style.width = w + 'px';
        row.el.style.transform = 'translate(0px,' + y + 'px)';
      }
    });
  };

  RaceChart.prototype.setMonth = function (month, animate, ms) {
    this.month = month;
    this.sync(animate, ms);
  };

  RaceChart.prototype.setKey = function (key, animate) {
    var self = this;
    this.key = key;
    this.rows.forEach(function (row) {
      var cls = key === 'all' ? 'row' : (row.key === key ? 'row is-selected' : 'row is-ghost');
      if (!animate) { row.el.setAttribute('class', cls); return; }
      var parts = [row.bar, row.badge, row.rank, row.name, row.value];
      var before = parts.map(function (p) { return getComputedStyle(p).fill; });
      row.el.setAttribute('class', cls);
      parts.forEach(function (p, k) {
        var to = getComputedStyle(p).fill;
        if (to !== before[k]) self.motion.fill(p, before[k], to, 160, 0);
      });
    });
  };

  RaceChart.prototype.barAnchor = function (key) {
    var row = this.rows.filter(function (r) { return r.key === key; })[0];
    return { x: this.barX + row.w / 2, yTop: row.y - this.barH / 2, yBottom: row.y + this.barH / 2 };
  };

  root.RaceChart = RaceChart;
})(window);
