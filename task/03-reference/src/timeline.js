/* 时间线控制：播放 / 暂停 / 重播、进度条、速度档、区域下拉、读数条与悬停提示框。
   月份推进用定时器；折线生长、条形换位、读数跳动等过渡全部交给 Web Animations API。 */
(function () {
  'use strict';

  var D = window.RIDES;
  if (!D || !window.LineChart || !window.RaceChart) return;

  var LAST = D.months.length;
  var TICK_MS = 900;                       // 1× 档每个月停留的毫秒数
  var fmtInt = window.RideFmt.int;

  var $ = function (id) { return document.getElementById(id); };
  var btnPlay = $('btn-play');
  var progress = $('progress');
  var progressWrap = $('progress-wrap');
  var speedBox = $('speed');
  var select = $('district');
  var rdMonth = $('rd-month');
  var rdScope = $('rd-scope');
  var rdTotal = $('rd-total');
  var rdYoy = $('rd-yoy');
  var raceNote = $('race-note');
  var lineNote = $('line-note');

  var EASE = getComputedStyle(document.documentElement).getPropertyValue('--ease').trim()
    || 'cubic-bezier(0.22, 0.8, 0.26, 1)';

  /* ---------- 动效助手：同一元素同一属性只保留一个进行中的过渡 ---------- */
  function createMotion(ease) {
    var live = new WeakMap();

    function track(el) {
      var m = live.get(el);
      if (!m) { m = { target: {} }; live.set(el, m); }
      return m;
    }

    function stop(m, prop) {
      if (m[prop]) { m[prop].cancel(); delete m[prop]; }
    }

    function start(m, el, prop, frames, ms, delay) {
      var a = el.animate(frames, { duration: ms, delay: delay || 0, easing: ease, fill: 'backwards' });
      m[prop] = a;
      a.onfinish = a.oncancel = function () { if (m[prop] === a) delete m[prop]; };
    }

    /* 改底值，再从当前显示值过渡到新底值。
       目标与上一次相同就不动；显示值已经在目标上就只改底值、停掉旧过渡。
       连续快速改目标时，显示值可能还停在起点而底值已是新目标，这时不能跳过。 */
    function move(el, prop, to, from, applyBase, frames, ms, delay) {
      var m = track(el);
      if (m.target[prop] === to) return;
      m.target[prop] = to;
      applyBase(to);
      stop(m, prop);
      if (from === to) return;
      start(m, el, prop, frames(from, to), ms, delay);
    }

    /* 一次性动效：不改底值 */
    function play(el, prop, frames, ms, delay) {
      var m = track(el);
      stop(m, prop);
      start(m, el, prop, frames, ms, delay);
    }

    function matrix(el) {
      var t = getComputedStyle(el).transform;
      return t && t !== 'none' ? new DOMMatrixReadOnly(t) : new DOMMatrixReadOnly();
    }

    return {
      width: function (el, to, ms, delay) {
        move(el, 'width', to, parseFloat(getComputedStyle(el).width),
          function (v) { el.style.width = v + 'px'; },
          function (f, t) { return [{ width: f + 'px' }, { width: t + 'px' }]; }, ms, delay);
      },
      translateX: function (el, to, ms, delay) {
        move(el, 'transform', to, matrix(el).m41,
          function (v) { el.style.transform = 'translateX(' + v + 'px)'; },
          function (f, t) { return [{ transform: 'translateX(' + f + 'px)' }, { transform: 'translateX(' + t + 'px)' }]; }, ms, delay);
      },
      translateY: function (el, to, ms, delay) {
        move(el, 'transform', to, matrix(el).m42,
          function (v) { el.style.transform = 'translate(0px,' + v + 'px)'; },
          function (f, t) { return [{ transform: 'translate(0px,' + f + 'px)' }, { transform: 'translate(0px,' + t + 'px)' }]; }, ms, delay);
      },
      scaleX: function (el, to, ms, delay) {
        move(el, 'transform', to, matrix(el).a,
          function (v) { el.style.transform = 'scaleX(' + v + ')'; },
          function (f, t) { return [{ transform: 'scaleX(' + f + ')' }, { transform: 'scaleX(' + t + ')' }]; }, ms, delay);
      },
      opacity: function (el, to, ms, delay) {
        move(el, 'opacity', to, parseFloat(getComputedStyle(el).opacity),
          function (v) { el.style.opacity = v; },
          function (f, t) { return [{ opacity: f }, { opacity: t }]; }, ms, delay);
      },
      fill: function (el, from, to, ms, delay) {
        if (from === to) return;
        play(el, 'fill', [{ fill: from }, { fill: to }], ms, delay);
      },
      pop: function (el, ms, delay) {
        play(el, 'transform', [{ transform: 'scale(0)' }, { transform: 'scale(1)' }], ms, delay);
      },
      fade: function (el, ms) {
        play(el, 'opacity', [{ opacity: 0 }, { opacity: 1 }], ms, 0);
      },
      rise: function (el, ms) {
        play(el, 'rise', [{ transform: 'translateY(3px)' }, { transform: 'none' }], ms, 0);
      },
      pulse: function (el, ms) {
        play(el, 'transform', [{ transform: 'scale(1)' }, { transform: 'scale(1.5)' }, { transform: 'scale(1)' }], ms, 0);
      },
      giveWay: function (els, ms, delay) {
        els.forEach(function (el) {
          play(el, 'opacity', [{ opacity: 1 }, { opacity: 0.25, offset: 0.5 }, { opacity: 1 }], ms, delay);
        });
      },
      finishAll: function () {
        document.getAnimations().forEach(function (a) {
          try { a.finish(); } catch (e) { /* 没有时长的动画不存在，这里只是保险 */ }
        });
      }
    };
  }

  /* ---------- 由数据文件算出的读数 ---------- */
  var totals = D.months.map(function (_, i) {
    return D.districts.reduce(function (s, d) { return s + D.rides[d][i]; }, 0);
  });

  function seriesOf(key) { return key === 'all' ? totals : D.rides[key]; }

  function yoyOf(key, i) {
    if (i < 12) return null;                 // 前 12 个月没有上年同月
    var s = seriesOf(key);
    return s[i] / s[i - 12] - 1;
  }

  function fmtYoy(v) {
    if (v === null) return '无数据';
    var t = Math.floor(v * 1000 + 0.5);      // 百分数保留一位小数
    var sign = t < 0 ? '-' : '+';
    t = Math.abs(t);
    return sign + Math.floor(t / 10) + '.' + (t % 10) + '%';
  }

  /* ---------- 状态 ---------- */
  var state = { month: 1, playing: false, finished: false, speed: 1, key: 'all' };
  var timer = null;
  var lastTick = 0;

  var motion = createMotion(EASE);
  var race = new window.RaceChart($('race'), D, motion, {
    onBar: function (d) { tipRace.show(function () { return describeBar(d); }); },
    onLeave: function () { tipRace.hide(); }
  });
  var line = new window.LineChart($('line'), D, motion, {
    onPoint: function (i) { tipLine.show(function () { return describePoint(i); }); },
    onLeave: function () { tipLine.hide(); }
  });

  function tickMs() { return TICK_MS / state.speed; }
  function tweenMs() { return Math.max(120, Math.min(240, tickMs() - 70)); }

  /* ---------- 悬停提示框 ---------- */
  function createTip(host, boxOf) {
    var el = document.createElement('div');
    el.className = 'tip';
    el.setAttribute('role', 'tooltip');
    el.setAttribute('aria-hidden', 'true');
    el.innerHTML = '<div class="tip__head"></div><div class="tip__main"><span class="tip__num"></span><span class="tip__unit">次</span></div><div class="tip__sub"></div>';
    host.appendChild(el);
    var head = el.children[0];
    var num = el.querySelector('.tip__num');
    var sub = el.children[2];
    var describe = null;

    function place() {
      if (!describe) return;
      var info = describe();
      head.textContent = info.head;
      num.textContent = info.value;
      sub.textContent = info.sub;
      var box = boxOf();
      var w = el.offsetWidth, h = el.offsetHeight;
      var left = Math.min(Math.max(info.x - w / 2, box.left), box.right - w);
      left = Math.max(box.left, left);
      var above = info.y - 10 - h;
      var below = info.yBelow !== undefined ? info.yBelow + 10 : info.y + 12;
      var onTop = above >= box.top;
      var top = onTop ? above : below;
      top = Math.max(box.top, Math.min(top, box.bottom - h));
      el.style.left = left + 'px';
      el.style.top = top + 'px';
      el.classList.toggle('is-above', onTop);
      el.classList.toggle('is-below', !onTop);
      el.style.setProperty('--notch', Math.min(Math.max(info.x - left, 14), w - 14) + 'px');
    }

    return {
      show: function (fn) {
        describe = fn;
        place();
        el.classList.add('is-on');
        el.setAttribute('aria-hidden', 'false');
      },
      refresh: function () { if (describe) place(); },
      hide: function () {
        describe = null;
        el.classList.remove('is-on');
        el.setAttribute('aria-hidden', 'true');
      }
    };
  }

  var tipRace = createTip($('race'), function () { return race.plotBox(); });
  var tipLine = createTip($('line'), function () { return line.plotBox(); });

  function describeBar(d) {
    var i = state.month - 1;
    var rank = race.ranks(state.month).rankOf[D.districts.indexOf(d)];
    var a = race.barAnchor(d);
    return {
      x: a.x, y: a.yTop, yBelow: a.yBottom,
      head: d + ' · ' + D.months[i],
      value: fmtInt(D.rides[d][i]),
      sub: '第 ' + rank + ' 名 · 同比 ' + fmtYoy(yoyOf(d, i))
    };
  }

  function describePoint(i) {
    var s = seriesOf(state.key);
    var a = line.pointAnchor(i);
    return {
      x: a.x, y: a.y,
      head: D.months[i] + ' · ' + (state.key === 'all' ? '全部区域' : state.key),
      value: fmtInt(s[i]),
      sub: '同比 ' + fmtYoy(yoyOf(state.key, i))
    };
  }

  /* ---------- 把状态画到界面 ---------- */
  function setText(el, text, cell, animate) {
    if (el.textContent === text) return;
    el.textContent = text;
    if (animate && cell) motion.rise(cell, 160);
  }

  function syncReadout(animate) {
    var i = state.month - 1;
    var s = seriesOf(state.key);
    setText(rdMonth, D.months[i], rdMonth.parentNode, animate);
    setText(rdScope, state.key === 'all' ? '全部区域' : state.key, rdScope.parentNode, animate);
    setText(rdTotal, fmtInt(s[i]), rdTotal.parentNode.parentNode, animate);
    setText(rdYoy, fmtYoy(yoyOf(state.key, i)), rdYoy.parentNode, animate);
  }

  function syncNotes() {
    var i = state.month - 1;
    var r = race.ranks(state.month);
    var leader = D.districts[r.rankOf.indexOf(1)];
    raceNote.textContent = D.months[i] + ' · ' +
      (state.key === 'all' ? '榜首 ' + leader : state.key + ' 第 ' + r.rankOf[D.districts.indexOf(state.key)] + ' 名');
    lineNote.textContent = state.key === 'all' ? '全部区域合计' : state.key + ' 单区';
  }

  function syncControls() {
    btnPlay.textContent = state.finished ? '重播' : (state.playing ? '暂停' : '播放');
    progress.value = String(state.month);
    progress.setAttribute('aria-valuetext', '第 ' + state.month + ' 个月（' + D.months[state.month - 1] + '）');
    progressWrap.style.setProperty('--p', String((state.month - 1) / (LAST - 1)));
    var buttons = speedBox.querySelectorAll('button');
    for (var k = 0; k < buttons.length; k++) {
      buttons[k].setAttribute('aria-checked', Number(buttons[k].getAttribute('data-speed')) === state.speed ? 'true' : 'false');
    }
    select.value = state.key;
  }

  function applyMonth(animate) {
    var ms = tweenMs();
    race.setMonth(state.month, animate, ms);
    line.setMonth(state.month, animate, ms);
    syncReadout(animate);
    syncNotes();
    syncControls();
    tipRace.refresh();
    tipLine.refresh();
  }

  function applyKey(animate) {
    race.setKey(state.key, animate);
    line.setKey(state.key, animate);
    syncReadout(animate);
    syncNotes();
    syncControls();
    tipRace.hide();
    tipLine.hide();
  }

  /* ---------- 时间线 ---------- */
  function arm() {
    clearTimeout(timer);
    timer = setTimeout(onTick, Math.max(0, lastTick + tickMs() - performance.now()));
  }

  function onTick() {
    if (!state.playing) return;
    lastTick += tickMs();
    state.month += 1;
    var done = state.month >= LAST;
    if (done) state.month = LAST;
    applyMonth(true);
    if (done) {
      state.playing = false;
      state.finished = true;            // 播完：进度停住，按钮变「重播」
      syncControls();
      motion.pulse(line.currentDot(), 280);
      return;
    }
    arm();
  }

  function play() {
    if (state.finished) {               // 重播：从第 1 个月重新开始
      state.finished = false;
      state.month = 1;
      applyMonth(true);
    }
    state.playing = true;
    lastTick = performance.now();
    arm();
    syncControls();
  }

  function pause() {
    state.playing = false;
    clearTimeout(timer);
    timer = null;
    motion.finishAll();                 // 暂停时把进行中的过渡落到位，暂停态与读数完全一致
    syncControls();
  }

  btnPlay.addEventListener('click', function () {
    if (state.playing) pause(); else play();
  });

  progress.addEventListener('input', function () {
    var m = Math.max(1, Math.min(LAST, Number(progress.value)));   // 先读滑块值：pause() 会把滑块重写回旧月份
    if (state.playing) pause();
    state.month = m;
    state.finished = state.month >= LAST;
    applyMonth(true);
  });

  speedBox.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!b) return;
    var s = Number(b.getAttribute('data-speed'));
    if (s === state.speed) return;
    state.speed = s;
    if (state.playing) arm();
    syncControls();
  });

  select.addEventListener('change', function () {
    if (select.value === state.key) return;
    state.key = select.value;
    applyKey(true);
  });

  window.addEventListener('resize', function () {
    race.layout();
    line.layout();
    tipRace.refresh();
    tipLine.refresh();
  });

  /* ---------- 启动 ---------- */
  applyMonth(false);

  [['.masthead', 0], ['.controls', 50], ['#panel-race', 110], ['#panel-line', 190]].forEach(function (p) {
    var el = document.querySelector(p[0]);
    if (!el) return;
    el.animate([{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'translateY(0)' }],
      { duration: 240, delay: p[1], easing: EASE, fill: 'backwards' });
  });
})();
