// Interactive, synthetic data only. State lasts until the tab is reloaded.
'use strict';
const $ = (id) => document.getElementById(id),
  m = $('modal'),
  photo = 'desk.png';
const paths = {
  grid: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  scan: 'M3 8V5a2 2 0 0 1 2-2h3 M16 3h3a2 2 0 0 1 2 2v3 M21 16v3a2 2 0 0 1-2 2h-3 M8 21H5a2 2 0 0 1-2-2v-3 M3 12h18 M8 8h8 M8 16h8',
  layers: 'M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5',
  history: 'M3 4v5h5 M3.8 9a9 9 0 1 1-.1 6 M12 7v5l3 2',
  gear: 'M9 4l1-2h4l1 2 2 1 2-.2 2 3.5-1 2v3.4l1 2-2 3.5-2-.2-2 1-1 2h-4l-1-2-2-1-2 .2-2-3.5 1-2v-3.4l-1-2 2-3.5L7 5z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0',
  book: 'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',
  edit: 'm15 5 4 4 M4 16l13-13q1-1 2 0l2 2q1 1 0 2L8 20l-5 1z',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2',
  pause: 'M8 5v14M16 5v14',
  play: 'M6 4v16l13-8z',
  down: 'M6 9l6 6 6-6',
  right: 'M9 6l6 6-6 6',
  cam: 'M9 5l1-2h4l1 2 1 1h4a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4z M16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
  eye: 'M2 12Q12-3 22 12 12 27 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  phone: 'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2 M11 18h2',
  hand: 'M7 12V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-6a1.5 1.5 0 1 1 3 0v7-4a1.5 1.5 0 1 1 3 0v7q0 7-6.5 7-3.5 0-5.5-3l-4-6q-.5-3 2-2l2 2z',
  expand: 'M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6',
  robot: 'M12 7V3H9 M6 7h12q2 0 2 2v9q0 2-2 2H6q-2 0-2-2V9q0-2 2-2 M1 12v4 M23 12v4 M9 12v3 M15 12v3',
  wave: 'M2 13h5l3-8 4 14 3-6h5',
  leaf: 'M4 17C-1 5 13 7 20 3c2 12-2 18-13 16 M3 22l12-12',
  send: 'm3 10 18-7-7 18-3-8z M11 13 21 3',
  chat: 'M21 11.5A9 8.5 0 0 1 9 20l-6 1 1-5A9 8.5 0 1 1 21 11.5 M8 10h8 M8 14h5',
  close: 'M5 5l14 14M5 19 19 5',
  shield: 'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M8 12l3 3 5-6',
  refresh: 'M3 4v6h6 M3 10A9 9 0 1 1 4 17',
  check: 'm5 12 4 4L20 5',
  swap: 'M3 7h17l-4-4 M21 17H4l4 4',
  timer: 'M20 14a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M10 2h4 M12 10v4l3 1 M19 7l2-2',
  monitor: 'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2 M12 18v3 M8 21h8',
  dots: 'M4 12h.1M12 12h.1M20 12h.1',
  bookmark: 'M6 3h12v18l-6-4-6 4z',
  coffee: 'M4 8h13v7q0 5-5 5H9q-5 0-5-5z M17 9h2q6 4-2 6 M7 3v2m5-2v2',
  plus: 'M5 12h14 M12 5v14',
  bell: 'M5 11a7 7 0 0 1 14 0v4l2 3H3l2-3z M10 21h4',
};
function i(n, s = 18) {
  return (
    '<svg aria-hidden="true" width="' +
    s +
    '" height="' +
    s +
    '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="' +
    (n == 'pause' ? 3 : 1.8) +
    '" stroke-linejoin="round" stroke-linecap="round"><path d="' +
    paths[n] +
    '"/></svg>'
  );
}
const esc = (x) =>
  String(x)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const btn = (a, t, c = 'outline', title = '') =>
  '<button type="button" class="' +
  c +
  '" data-a="' +
  a +
  '" ' +
  (title ? 'aria-label="' + title + '" title="' + title + '"' : '') +
  '>' +
  t +
  '</button>';
const toggle = (a, t, on, hideLabel = false) =>
  '<button type="button" class="toggle" role="switch" aria-label="' +
  t +
  '" aria-checked="' +
  on +
  '" data-a="' +
  a +
  '">' +
  (hideLabel ? '' : t) +
  '<i class="switch"></i></button>';
const head = (ic, t, r = '') => '<div class="line head"><h2>' + i(ic, 19) + t + '</h2>' + r + '</div>';
const fmt = (x) => [Math.floor(x / 60) % 60, x % 60].map((a) => String(a).padStart(2, '0')).join(':'),
  clock = (x) => String(Math.floor(x / 3600)).padStart(2, '0') + ':' + fmt(x);
$('gear').innerHTML = i('gear', 17);
$('restart').innerHTML = i('refresh', 15) + '重新演示';
const defaults = () => ({
  task: '阅读论文，核对表 2 的数据',
  mode: 'allow',
  t: 1935,
  until: 2020,
  permitAt: 1900,
  total: 120,
  boxes: true,
  preview: true,
  paused: false,
  pref: true,
  step: '',
  tone: '温和',
  cam: true,
  x: 0,
  y: 0,
  light: 85,
  heldAt: 1900,
  held: true,
  flow: [],
  guide: 1,
});
let s,
  tab = 0,
  filter = '全部',
  tid;
const views = ['总览', '感知与设备', '记忆与偏好', '事件回放'];
const modes = {
  allow: ['保持安静', '你约好了用两分钟查资料，时间还没到。', '安静陪伴', '查资料许可生效', 'leaf'],
  ask: ['还需要继续查资料吗？', '两分钟已到，我只问这一次。', '等待回应', '查资料许可到期', 'chat'],
  check: [
    '需要我稍后再问吗？',
    '已持续手持手机，当前没有查资料的约定。',
    '等待回应',
    '用途尚未确认',
    'chat',
  ],
  focus: ['保持安静', '专注手头的事，有需要随时叫我。', '安静陪伴', '未触发提醒', 'leaf'],
  think: ['留点时间给你', '已开启思考保护，期间不会主动询问。', '安静陪伴', '思考保护生效', 'leaf'],
  later: ['稍后再问', '等到约定时间，我会回来确认一次。', '安静等候', '已约定回访', 'clock'],
  due: [
    '现在方便收尾吗？',
    '五分钟到了。可以记下下一步，也可以继续。',
    '等待回应',
    '按约回访一次',
    'clock',
  ],
  offer: [
    '要先记下进度吗？',
    '你希望读论文时先保存下一步，回来就能接着做。',
    '等你确认',
    '已匹配阅读偏好',
    'bookmark',
  ],
  delay: ['还需要多长时间？', '你说还差一点，我可以等会儿再来问。', '等你确认', '询问收尾时间', 'clock'],
  rest: ['安心休息', '休息期间我会停止观察，回来时告诉我一声。', '休息中', '停止模拟感知', 'coffee'],
  back: ['欢迎回来', '继续上次的任务吗？', '准备接续', '恢复原任务', 'book'],
  pause: ['已暂停', '计时和模拟感知均已暂停，待提醒已撤销。', '暂停中', '用户已暂停', 'pause'],
  unknown: ['暂不判断', '手持证据不完整。我会等画面恢复后再判断。', '等待线索', '缺少感知证据', 'eye'],
  quiet: ['本轮勿扰', '只回应你的主动操作，已有提醒已撤销。', '安静陪伴', '勿扰已开启', 'leaf'],
};
function msg() {
  let a = [...modes[s.mode]];
  if (s.mode == 'allow' && s.guide === 3) a[1] = '已延长两分钟。约定有效时，留白会继续等待。';
  if (s.mode == 'focus' && s.guide === 3) a[1] = '你已放下手机。这次约定结束，不再追问。';
  if (!s.guide && s.mode == 'allow' && s.tone == '简洁') a[1] = '查资料许可有效，暂不提醒。';
  if (s.mode == 'ask' && s.tone == '简洁') a[0] = '继续查资料吗？';
  if (s.mode == 'back')
    a[1] = s.step ? '上次记下了「' + s.step + '」' : '还没有保存下一步，可以继续原任务。';
  if (s.mode == 'rest' && s.step) a[1] = '进度已保存。休息期间我会停止观察。';
  return a;
}
const asking = () => ['ask', 'check', 'offer', 'delay', 'due', 'back'].includes(s.mode);
function add(title, desc, src = '本人操作', mode = s.mode, t = s.t) {
  s.flow.unshift({
    t,
    title,
    desc,
    src,
    mode,
    task: s.task,
    pref: s.pref,
    held: s.held && t >= s.heldAt,
    until: t ? s.until : 0,
    cam: s.cam,
  });
  s.flow.length = Math.min(80, s.flow.length);
}
function setup() {
  s = defaults();
  tab = 0;
  filter = '全部';
  add('开始专注', s.task, '本人操作', 'focus', 0);
  add('允许查资料', '使用手机查资料，限时两分钟', '本人约定', 'allow', 1900);
  add('检测到持机', '手机与手部接触，位置发生变化', '模拟感知', 'allow', 1900);
  add('保持安静', '查资料许可仍有效，暂不打扰', '本地规则');
  render();
}
function toast(t) {
  clearTimeout(tid);
  $('toast').textContent = t;
  $('toast').hidden = false;
  tid = setTimeout(() => ($('toast').hidden = true), 2900);
}
function face() {
  let sleep = ['pause', 'rest'].includes(s.mode),
    q = asking();
  let eyes = sleep
    ? '<path d="M47 46q8 10 16 0m34 0q8 10 16 0" fill="none" stroke="white" stroke-width="5" stroke-linecap="round"/>'
    : '<g class="blink" fill="white"><rect x="47" y="33" width="15" height="' +
      (q ? 24 : 21) +
      '" rx="7.5"/><rect x="98" y="33" width="15" height="' +
      (q ? 24 : 21) +
      '" rx="7.5"/></g>';
  return (
    '<div class="face"><svg viewBox="0 0 160 105" id="monitor" aria-label="留白的模拟表情"><g id="eyes">' +
    eyes +
    '<path d="M69 66q11 ' +
    (q ? 3 : sleep ? 2 : 12) +
    ' 22 0" fill="none" stroke="white" stroke-width="4" stroke-linecap="round"/></g></svg></div>'
  );
}
const active = () => s.cam && !['pause', 'rest'].includes(s.mode);
function cam(large = false) {
  let shown = active() && s.preview && s.mode != 'unknown' && s.held;
  let label = !s.cam
    ? '模拟感知已关闭'
    : !active()
      ? '感知已暂停'
      : !s.preview
        ? '已隐藏预览'
        : s.mode == 'unknown'
          ? '模拟遮挡 · 线索不足'
          : s.mode === 'focus'
            ? '当前未持续持机'
            : '此场景没有预设画面';
  return (
    '<div class="cam">' +
    (shown
      ? '<img src="' +
        photo +
        '" alt="预设桌面图，手持手机，旁边摊开一篇论文"><div class="hud"><i class="dot"></i>模拟画面</div>' +
        (s.boxes
          ? '<div class="boxdetect"><span>手机</span></div><div class="boxdetect paperbox"><span>纸质资料</span></div>'
          : '') +
        '<span class="stamp num" id="stamp">' +
        clock(50400 + s.t) +
        '</span>' +
        (large ? '' : btn('expand', i('expand', 16), 'expand', '放大画面'))
      : '<div class="shade">' +
        i('cam', 26) +
        label +
        btn(
          !s.cam
            ? 'cam'
            : !s.preview
              ? 'preview'
              : !active()
                ? 'resume'
                : s.mode === 'unknown'
                  ? 'clearView'
                  : 'allowed',
          !s.cam
            ? '开启模拟感知'
            : !s.preview
              ? '显示画面'
              : !active()
                ? '继续'
                : s.mode === 'unknown'
                  ? '恢复画面'
                  : '回到查资料场景',
          'plain',
        ) +
        '</div>') +
    '</div>'
  );
}
function camera() {
  let visible = active() && s.held && s.mode != 'unknown';
  return (
    '<section class="card pad first">' +
    head('cam', '第一视角与场景感知', toggle('boxes', '示意框', s.boxes)) +
    cam() +
    '<div class="camtools">' +
    btn('scenes', '切换场景', 'outline') +
    btn('preview', s.preview ? '隐藏画面' : '显示画面') +
    btn('devices', tab == 1 ? '回到总览' : '设备设置') +
    '</div><p class="sdesc"><b>场景说明　</b>' +
    (visible
      ? '手持手机，桌上有论文。手机内容未知。'
      : active()
        ? '没有可靠的持机证据。'
        : '桌面感知已暂停。') +
    '</p></section>'
  );
}
function buddy() {
  return (
    '<section class="card pad companion">' +
    head('robot', '表情镜像与视线', '<span class="tiny">' + msg()[2] + '</span>') +
    '<div class="mirror">' +
    face() +
    '<div class="gazeBlock"><div id="axis" class="axis" role="group" tabindex="0" title="拖动或用方向键调整视线，Home 回中" aria-label="调整模拟视线，使用方向键移动，Home 回中"><i id="pointer"></i></div><div class="line axisRow"><span class="num" id="coords"></span>' +
    btn('center', '回中', 'ghost') +
    '</div></div></div><label class="range flex">屏幕亮度<input id="light" type="range" min="10" max="100" value="' +
    s.light +
    '"><output id="pct" class="num"></output></label><div class="line device">松果 CAM 表情模拟' +
    btn('tone', s.tone + '模式' + i('right', 12), 'ghost') +
    '</div></section>'
  );
}
function syncFace() {
  if (!$('eyes')) return;
  $('pointer').style.left = 50 + s.x * 1.46 + '%';
  $('pointer').style.top = 50 - s.y * 2.15 + '%';
  $('eyes').style.transform = 'translate(' + s.x * 0.86 + 'px,' + -s.y * 1.12 + 'px)';
  $('coords').textContent = 'X ' + s.x + '°  Y ' + s.y + '°';
  $('monitor').style.opacity = s.light / 100;
  $('pct').value = s.light + '%';
}
const fitBoxes = new ResizeObserver((items) => {
  for (let {
    target,
    contentRect: { width: w, height: h },
  } of items) {
    let x = target.querySelector('.boxdetect:not(.paperbox)');
    if (!x || !w) continue;
    let frameWidth = Math.max(w, (h * 1672) / 941);
    const offset =
      (frameWidth - w) * (target.closest('.first') && matchMedia('(min-width:1111px)').matches ? 0.6 : 0.5);
    x.style.left = frameWidth * 0.638 - offset + 'px';
    x.style.width = frameWidth * 0.165 + 'px';
  }
});
function setupPad() {
  if (!$('axis')) return;
  const pad = $('axis'),
    set = (x, y) => {
      s.x = Math.max(-30, Math.min(30, Math.round(x)));
      s.y = Math.max(-20, Math.min(20, Math.round(y)));
      syncFace();
    };
  function drag(e) {
    let b = pad.getBoundingClientRect();
    set(((e.clientX - b.left) / b.width - 0.5) * 68, (0.5 - (e.clientY - b.top) / b.height) * 46);
  }
  pad.onpointerdown = (e) => {
    pad.setPointerCapture(e.pointerId);
    drag(e);
  };
  pad.onpointermove = (e) => {
    if (pad.hasPointerCapture(e.pointerId)) drag(e);
  };
  pad.onkeydown = (e) => {
    let d = {
      ArrowLeft: [-2, 0],
      ArrowRight: [2, 0],
      ArrowDown: [0, -2],
      ArrowUp: [0, 2],
      Home: [-s.x, -s.y],
    }[e.key];
    if (d) {
      e.preventDefault();
      set(s.x + d[0], s.y + d[1]);
    }
  };
  $('light').oninput = (e) => {
    s.light = Number(e.target.value);
    syncFace();
  };
  syncFace();
}
function spanText(x) {
  return x >= 3600 ? clock(x) : fmt(x);
}
function plot() {
  const now = s.t,
    origin = now - 60;
  function track(begin, end, y, color, expired = false) {
    let a = Math.max(0, Math.min(600, (begin - origin) * 10)),
      b = Math.max(a, Math.min(600, (end - origin) * 10));
    if (expired && b === 600) b = 596; // Leave the falling edge visible on the exact expiry tick.
    if (b <= a)
      return (
        '<path d="M0 ' +
        y +
        'H600" stroke="' +
        color +
        '" stroke-width="1.45" vector-effect="non-scaling-stroke"/>'
      );
    return (
      '<rect x="' +
      a +
      '" y="' +
      (y - 14) +
      '" width="' +
      (b - a) +
      '" height="14" fill="' +
      color +
      '" opacity=".075"/><path d="M0 ' +
      y +
      'H' +
      a +
      'v-14H' +
      b +
      (b < 600 ? 'v14H600' : '') +
      '" stroke="' +
      color +
      '" fill="none" stroke-width="1.6" vector-effect="non-scaling-stroke"/>'
    );
  }
  let valid = s.mode == 'allow' || s.mode == 'think' || s.mode == 'later',
    end = valid ? s.until : s.mode == 'ask' ? s.expiry : 0,
    beg = s.mode === 'allow' || s.mode === 'ask' ? s.permitAt : valid ? s.until - s.total : 0;
  return (
    '<div class="chartlabels"><span>持续持机</span><span>' +
    (s.mode == 'think' ? '思考保护' : s.mode == 'later' ? '预约等待' : '查资料许可') +
    '</span></div><div class="plot"><svg viewBox="0 0 600 62" preserveAspectRatio="none" aria-label="最近一分钟的状态，高位表示有效，低位表示未生效"><path d="M0 0v60 M150 0v60 M300 0v60 M450 0v60 M600 0v60" fill="none" stroke="#d9deea" stroke-dasharray="2 3"/>' +
    track(s.held ? s.heldAt : 0, s.held ? now : 0, 21, '#343a4a') +
    track(beg, end, 52, '#2548d3', s.mode === 'ask') +
    '</svg><div class="line num">' +
    [60, 45, 30, 15, 0]
      .map((n) => '<span>' + (n ? (now >= 3600 ? clock(now - n) : fmt(now - n)) : '现在') + '</span>')
      .join('') +
    '</div></div>'
  );
}
// The walkthrough points at the actual workspace actions. Free exploration uses the same transitions.
function guide() {
  const step = s.guide;
  const messages = [
    '',
    '假如手机一直没放下，时间到了会怎样？',
    '画面没变，约定到期了。你想怎么回答？',
    '现在可以自由探索。试试「我在思考」吧。',
  ];
  const actions =
    step === 1
      ? btn('fast', '快进到期' + i('right', 16), 'btn')
      : step === 2
        ? btn('extend', '再给我两分钟', 'btn') + btn('down', '已放下手机')
        : btn('explore', '自由体验' + i('right', 16), 'btn');
  const bars = [1, 2, 3].map((n) => '<i class="' + (n <= step ? 'reached' : '') + '"></i>').join('');
  return (
    '<section class="guide" aria-label="体验引导">' +
    '<div class="guide-text"><div class="guide-step"><span class="bars" aria-hidden="true">' +
    bars +
    '</span>' +
    (step === 3 ? '引导完成' : '体验引导 ' + step + ' / 3') +
    '</div><p>' +
    messages[step] +
    '</p></div>' +
    '<div class="guide-buttons">' +
    actions +
    (step < 3 ? btn('skip', '跳过引导', 'ghost') : '') +
    '</div></section>'
  );
}
function hero() {
  let [title, desc, , reason, ic] = msg(),
    label = ['allow', 'ask'].includes(s.mode)
      ? '查资料剩余'
      : s.mode == 'think'
        ? '保护剩余'
        : '回访倒计时';
  let options = {
    allow: [['down', '已放下手机']],
    focus: [['scenes', '切换场景']],
    ask: [
      ['extend', '再给我两分钟'],
      ['down', '已放下手机'],
    ],
    check: [
      ['extend', '我在查资料'],
      ['down', '已放下手机'],
    ],
    offer: [
      ['save', '记下进度'],
      ['later', '五分钟后再问'],
    ],
    delay: [
      ['later', '再给我五分钟'],
      ['save', '存进度'],
    ],
    due: [
      ['save', '存进度'],
      ['cancel', '继续工作'],
    ],
    rest: [['resume', '我回来了']],
    back: [
      ['cancel', '继续任务'],
      ['save', '修改进度'],
    ],
    pause: [['resume', '继续专注']],
    quiet: [['cancel', '退出勿扰']],
    later: [['cancel', '取消回访']],
    think: [['cancel', '结束保护']],
    unknown: [['clearView', '恢复画面']],
  };
  let remain = Math.max(0, s.until - s.t);
  const stat = (name, id, value) =>
    '<div class="metric"><div class="label">' + name + '</div><b id="' + id + '">' + value + '</b></div>';
  const actions = (options[s.mode] || [])
    .map(([k, t], idx) => btn(k, t, idx || remain ? 'outline' : 'btn'))
    .join('');
  const controls =
    '<div class="tools">' +
    btn('why', '决策依据' + i('right', 13), 'link') +
    btn(
      s.paused || s.mode == 'rest' ? 'resume' : 'pause',
      s.paused || s.mode == 'rest' ? i('play', 13) + '继续' : i('pause', 13) + '暂停',
      'ghost',
    ) +
    '</div>';
  return (
    '<section class="card workspace">' +
    head('wave', '当前工作空间', controls) +
    '<div class="task flex"><h1>' +
    esc(s.task) +
    '</h1>' +
    btn('edit', i('edit', 15), 'icon', '编辑任务') +
    '</div>' +
    '<div class="status" role="status" tabindex="-1"><strong>' +
    esc(title) +
    '</strong><span>' +
    esc(desc) +
    '</span></div>' +
    '<div class="metrics">' +
    stat('任务时长', 'timer', clock(s.t)) +
    stat('持续持机', 'duration', s.held ? spanText(s.t - s.heldAt) : '—') +
    stat(
      remain || s.mode === 'ask' ? label : '待提醒',
      'left',
      remain || s.mode === 'ask' ? fmt(remain) : '—',
    ) +
    stat('干预等级', 'level', asking() ? 'L2<small>提示</small>' : 'L0<small>静默</small>') +
    '</div>' +
    '<div class="chart" id="chart" title="最近 60 秒，高位表示条件成立，低位表示未生效">' +
    plot() +
    '</div>' +
    (s.guide
      ? guide()
      : '<div class="actrow flex">' + (remain ? btn('fast', '快进到期', 'btn') : '') + actions + '</div>') +
    '</section>'
  );
}
function entries(all = false) {
  let out = '';
  s.flow.forEach((e, j) => {
    if ((all && filter != '全部' && e.src != filter) || (!all && j >= 3)) return;
    out += btn(
      'log:' + j,
      '<time>' +
        clock(50400 + e.t) +
        '</time><span class="mark ' +
        (['check', 'ask', 'due'].includes(e.mode) ? 'gold' : '') +
        '"></span><div class="description"><b>' +
        esc(e.title) +
        '</b><span class="break">' +
        esc(e.desc) +
        '</span></div><span class="tag">' +
        esc(e.src) +
        '</span>' +
        i('right', 15),
      'entry',
    );
  });
  return out || '<p class="note">本轮暂无此类事件。</p>';
}
function timeline() {
  return (
    '<section class="card timeline">' +
    head('wave', '决策记录', btn('logs', '查看全部' + i('right', 13), 'ghost')) +
    '<div>' +
    entries() +
    '</div></section>'
  );
}
// Only exact examples can trigger an action. Free-form input never goes to a service.
const examples = [
  ['think', '我在思考'],
  ['almost', '还差一点'],
  ['later', '五分钟后再问'],
  ['save', '存进度'],
  ['rest', '休息一下'],
  ['extend', '再给我两分钟'],
  ['quiet', '本轮勿扰'],
  ['cancel', '取消'],
  ['down', '已放下手机'],
];
function chat() {
  const locked = s.paused || ['rest', 'quiet'].includes(s.mode);
  const quick = examples
    .slice(0, 5)
    .map(([a, t]) => btn(a, t, 'quick'))
    .join('');
  return (
    '<section class="card chat">' +
    head('chat', '对话与约定', btn('help', '示例指令', 'ghost')) +
    (locked
      ? '<p class="small">请先' + (s.mode === 'quiet' ? '退出勿扰' : '继续任务') + '，再试试其他约定。</p>'
      : '<div class="suggests flex">' +
        quick +
        '</div>' +
        '<form class="field" id="chat"><input id="say" autocomplete="off" maxlength="100" placeholder="输入示例指令，或点击上方短句" aria-label="输入示例指令"><button type="submit" class="btn">发送</button></form>') +
    '</section>'
  );
}

function setting(a, b, c) {
  return (
    '<div class="setting"><div class="grow break"><h3>' + a + '</h3><p>' + b + '</p></div>' + c + '</div>'
  );
}
const pageTitle = (t, action) => '<div class="bar line"><h1>' + t + '</h1>' + action + '</div>';
function page() {
  if (tab == 1)
    return (
      pageTitle('感知与设备', btn('scenes', i('swap', 16) + '切换场景')) +
      '<div class="grid"><div class="stack">' +
      camera() +
      buddy() +
      '</div><section class="card pad">' +
      head('scan', '模拟设置') +
      setting(
        '模拟感知',
        '使用内置的虚构桌面图，不访问真实摄像头。',
        toggle('cam', '模拟感知', s.cam, true),
      ) +
      setting('显示预览', '隐藏画面时仍保留模拟事件。', toggle('preview', '显示预览', s.preview, true)) +
      setting('示意框', '位置为预设，仅用于标明画面中的物品。', toggle('boxes', '示意框', s.boxes, true)) +
      setting('麦克风', '本演示仅使用文字和按钮。', '<span class="tag">未接入</span>') +
      setting('松果 CAM', '小屏展示的是模拟表情。', '<span class="tag">未连接</span>') +
      setting('MiniCPM', '本演示不调用模型。', '<span class="tag">未调用</span>') +
      '<div class="note">桌面图片是预设场景。无法从手机背面确认用途。</div>' +
      btn('home', '回到工作台', 'btn') +
      '</section></div>'
    );
  if (tab == 2)
    return (
      pageTitle('记忆与偏好', btn('home', '回到工作台' + i('right', 15))) +
      '<section class="card pad">' +
      head(
        'bookmark',
        '任务进度',
        btn('save', i('edit', 15) + (s.step ? '修改进度' : '记下下一步'), 'plain'),
      ) +
      setting(
        esc(s.task),
        esc(s.step || '还没有保存进度。休息前可以留一句话。'),
        s.step ? btn('remove', '删除', 'ghost danger') : '',
      ) +
      '</section><section class="card pad">' +
      head('layers', '阅读偏好', '<span class="tag">本地模拟</span>') +
      setting(
        '说「还差一点」时，优先询问是否保存进度',
        '适用范围为阅读任务。关闭后会先询问还需要几分钟。',
        toggle('pref', '优先保存进度', s.pref, true),
      ) +
      setting(
        '交流风格',
        '调整询问时的措辞，不改变提醒权限。',
        btn('tone', s.tone + i('right', 14), 'plain'),
      ) +
      '<div class="note">切换偏好后，试说一次「还差一点」，观察助手会如何回应。</div>' +
      btn('almost', '试说「还差一点」', 'btn') +
      '</section><section class="card pad">' +
      head('clock', '临时约定') +
      setting(
        s.until > s.t
          ? s.mode == 'allow'
            ? '查资料许可'
            : s.mode == 'later'
              ? '稍后回访'
              : '思考保护'
          : '暂无计时约定',
        s.until > s.t ? '本轮有效，截止至 ' + clock(50400 + s.until) : '刷新页面会清空演示记录。',
        s.until > s.t ? btn('cancel', '取消约定') : '',
      ) +
      '</section>'
    );
  if (tab == 3)
    return (
      pageTitle('事件回放', btn('home', '回到工作台' + i('right', 15))) +
      '<section class="card pad">' +
      head(
        'history',
        '本轮事件 · ' + s.flow.length + ' 条',
        btn('compare', '对照演示' + i('right', 15), 'link'),
      ) +
      '<div class="seg">' +
      ['全部', '模拟感知', '本人约定', '本地规则', '本人操作']
        .map((f) => btn('filter:' + f, f, filter == f ? 'selected' : ''))
        .join('') +
      '</div><div class="logbox">' +
      entries(true) +
      '</div></section>'
    );
  return (
    '<div class="grid"><div class="stack">' +
    camera() +
    buddy() +
    '</div><div class="stack">' +
    hero() +
    timeline() +
    chat() +
    '</div></div>'
  );
}
function render() {
  let draft = $('say')?.value || '',
    typing = document.activeElement === $('say');
  let navNotes = [
    s.paused ? '暂停' : s.mode == 'rest' ? '休息' : s.freeze ? '冻结' : '',
    '',
    Number(s.pref) + Number(!!s.step),
    s.flow.length,
  ];
  $('nav').innerHTML =
    views
      .map((v, j) =>
        btn(
          'tab:' + j,
          '<span class="navlong">' +
            v +
            '</span><span class="navshort">' +
            ['总览', '感知', '记忆', '回放'][j] +
            '</span>' +
            (navNotes[j] !== '' ? '<em>' + navNotes[j] + '</em>' : ''),
          tab == j ? 'selected' : '',
        ),
      )
      .join('') +
    btn('compare', '<span class="navlong">规则对照</span><span class="navshort">对照</span>', '');
  $('nav').querySelector('.selected').setAttribute('aria-current', 'page');
  $('main').classList.toggle('guided', !!s.guide && !tab);
  $('main').innerHTML =
    '<div class="' +
    (tab ? 'subpage' : '') +
    '">' +
    page() +
    '</div>' +
    '<footer class="line bottom"><span class="sim-info">预设画面与事件，不访问摄像头、麦克风或模型。刷新后重置。</span>' +
    '<span>留白 · 在线交互体验</span></footer>';
  fitBoxes.disconnect();
  document.querySelectorAll('.first .cam').forEach((e) => fitBoxes.observe(e));
  setupPad();
  if ($('say')) {
    $('say').value = draft;
    if (typing) $('say').focus();
  }
}
function modal(title, html, wide = false) {
  m.className = wide ? 'wide' : '';
  m.innerHTML =
    '<div class="line head"><h2 id="mt">' +
    title +
    '</h2>' +
    btn('close', i('close', 20), 'icon', '关闭') +
    '</div>' +
    html;
  if (!m.open) m.showModal();
}
function choose(a, ic, t, d, on = false) {
  return btn(
    a,
    '<span class="ico">' +
      i(ic, 20) +
      '</span><span class="grow"><b>' +
      t +
      '</b><span class="small">' +
      d +
      '</span></span>' +
      i(on ? 'check' : 'right', 16),
    'choice' + (on ? ' selected' : ''),
  );
}
function edit(step) {
  modal(
    step ? '记下下一步' : '编辑任务名称',
    '<form id="' +
      (step ? 'step' : 'task') +
      '"><label class="small">' +
      (step ? '回来后从哪里继续？仅在本页保留。' : '为模拟任务取名，刷新页面后清空。') +
      '<input id="val" maxlength="' +
      (step ? 65 : 28) +
      '" required placeholder="例如核对表 2 的单位" value="' +
      esc(step ? s.step : s.task) +
      '"></label>' +
      (step ? '<div style="margin-top:12px">' + btn('sample', '填入示例', 'quick') + '</div>' : '') +
      '<div class="footer">' +
      btn('close', '取消', 'ghost') +
      (step ? '<button class="outline" value="rest">保存并休息</button>' : '') +
      '<button class="btn" value="save">保存</button></div></form>',
  );
  $('val').focus();
  $('val').select();
}
function detail(e, now = false) {
  let mode = now ? s.mode : e.mode,
    at = now ? s.t : e.t,
    when = now ? s.until : e.until,
    isHeld = now ? s.held : e.held,
    isCam = now ? s.cam : e.cam;
  modal(
    now ? '当前决策依据' : '事件详情 · ' + clock(50400 + at),
    '<p class="small break">' +
      esc(now ? s.task : e.task) +
      '</p><div class="note">' +
      (now ? esc(msg()[0]) : esc(e.title) + ' · ' + esc(e.desc)) +
      '</div>' +
      setting(
        '可见线索',
        !isCam || ['rest', 'pause', 'unknown'].includes(mode)
          ? '无可靠画面。'
          : isHeld
            ? '手持手机，桌上有纸质资料。手机内容未知。'
            : '没有持续持机证据。',
        '<span class="tag">模拟</span>',
      ) +
      setting('当时的约定', esc(modes[mode][3]) + (when > at ? ' · 剩余 ' + fmt(when - at) : ''), '') +
      setting('决策来源', '预设规则，仅在浏览器内模拟。', '<span class="tag">MiniCPM 未调用</span>') +
      setting(
        '执行结果',
        askingFor(mode)
          ? '屏幕显示一次询问，等待本人回应。'
          : mode == 'rest' || mode == 'pause'
            ? '已暂停感知。'
            : '保持安静，不发出语音。',
        '',
      ) +
      '<div class="footer">' +
      btn('compare', '对照演示', 'plain') +
      btn('close', '知道了', 'btn') +
      '</div>',
  );
}
const askingFor = (k) => ['ask', 'check', 'offer', 'delay', 'due', 'back'].includes(k);
function go(mode, seconds = 0, title = '', source = '本人操作', desc = '', guideStep = 0) {
  s.guide = guideStep;
  const previous = s.mode;
  s.mode = mode;
  s.paused = mode == 'pause';
  s.total = seconds;
  s.until = seconds ? s.t + seconds : 0;
  if (mode == 'ask') {
    s.expiry = s.t;
    if (previous != 'allow' || !s.held || s.t - s.heldAt < 10) s.heldAt = s.t - 120;
    if (previous !== 'allow') s.permitAt = s.t - 120;
  }
  if (mode === 'allow' && !['allow', 'ask'].includes(previous)) s.permitAt = s.t;
  if (mode == 'allow' && !s.held) s.heldAt = s.t;
  if (mode == 'check') s.heldAt = s.t - 15;
  if (
    ['focus', 'rest', 'pause', 'back', 'unknown', 'think', 'quiet', 'later', 'offer', 'delay'].includes(
      mode,
    )
  )
    s.held = false;
  if (['allow', 'ask', 'check'].includes(mode)) {
    s.held = true;
    s.cam = true;
    s.preview = true;
  }
  add(title || msg()[3], desc || msg()[1], source);
  tab = 0;
  render();
  showWorkspace();
}
function showWorkspace() {
  const current = document.querySelector('.workspace .status');
  if (!current) return;
  current.focus({ preventScroll: true });
  if (current.getBoundingClientRect().top < 0) window.scrollTo(0, 0);
}

function jump() {
  if (s.mode == 'allow')
    go('ask', 0, '查资料许可到期', '本地规则', '持续持机，询问一次', s.guide === 1 ? 2 : 0);
  else if (s.mode == 'later') go('due', 0, '按时回访', '本地规则');
  else if (s.mode == 'think') go('focus', 0, '思考保护结束', '本地规则');
}
function act(a) {
  const [key, v] = a.split(':');
  if (key == 'skip' || key == 'explore') {
    s.guide = 0;
    render();
    showWorkspace();
    toast('已进入自由体验，可随时点「重新演示」');
    return;
  }
  if (key == 'tab') {
    tab = +v;
    filter = '全部';
    render();
    window.scrollTo(0, 0);
    return;
  }
  if (key == 'center') {
    s.x = s.y = 0;
    syncFace();
    return;
  }
  if (key == 'filter') {
    filter = v;
    render();
    return;
  }
  if (key == 'log') return detail(s.flow[+v]);
  if (key == 'why') return detail(s.flow[0], true);
  if (key == 'scenes')
    return modal(
      '切换模拟场景',
      '<p class="small">切换会替换当前约定，进度和偏好保留到刷新为止。</p>' +
        choose(
          'allowed',
          'phone',
          '拿起手机 · 已获许可',
          '在查资料的两分钟内，保持安静。',
          s.mode == 'allow',
        ) +
        choose('expired', 'clock', '许可刚刚到期', '同一持机画面，此时应询问一次。', s.mode == 'ask') +
        choose('check', 'eye', '持续持机 · 无许可', '持续持机已满十秒，先问一句。', s.mode == 'check') +
        choose('unknown', 'scan', '画面被遮挡', '证据不足，不升级提醒。', s.mode == 'unknown') +
        choose('think', 'leaf', '我在思考', '留出五分钟，不主动打扰。', s.mode == 'think') +
        choose(
          'almost',
          'bookmark',
          '我还差一点',
          '查看长期偏好如何改变回应。',
          s.mode == 'offer' || s.mode == 'delay',
        ) +
        choose('rest', 'coffee', '休息与任务恢复', '暂停感知，回来时接续进度。', s.mode == 'rest'),
    );
  if (key == 'expand')
    return modal(
      '第一视角 · 模拟画面',
      cam(true) +
        '<div class="line" style="margin-top:16px">' +
        toggle('boxes', '显示示意框', s.boxes) +
        '<span class="small">示意图 · 未访问摄像头</span></div>',
      true,
    );
  if (key == 'settings' || key == 'about')
    return modal(
      '交互模拟设置',
      '<div class="note">画面与事件均为预设。演示在浏览器内运行，不调用 MiniCPM，不访问摄像头或麦克风。刷新页面会清空进度。</div>' +
        setting(
          '模拟计时',
          '引导时手动推进。自由体验时打开弹窗会暂停计时。',
          toggle('freeze', '冻结时间', !!s.freeze),
        ) +
        setting('交流风格', '选择提示语气。', btn('tone', s.tone + i('right', 14), 'plain')) +
        setting('画面与设备', '控制模拟感知与预览。', btn('devices', '查看设备', 'plain')) +
        '<div class="footer">' +
        btn('reset', '重新演示', 'outline') +
        btn('close', '完成', 'btn') +
        '</div>',
    );
  if (key == 'tone')
    return modal(
      '交流风格',
      choose('warm', 'leaf', '温和', '还需要继续查资料吗？', s.tone == '温和') +
        choose('brief', 'wave', '简洁', '继续查资料吗？', s.tone == '简洁'),
    );
  if (key == 'compare')
    return modal(
      '同一画面，为什么有时安静，有时询问？',
      '<p class="small">手机一直拿在手里。切换约定，看看留白会做什么。</p>' +
        setting('查资料许可有效', '还在约好的两分钟内，暂不打扰。', btn('allowed', '试试等待', 'plain')) +
        setting(
          '查资料许可到期',
          '两分钟已到，还没放下手机，只问一次。',
          btn('expired', '试试询问', 'plain'),
        ) +
        setting(
          '持机但没有许可',
          '持续持机满十秒时，询问是否在查资料。',
          btn('check', '试试无许可', 'plain'),
        ) +
        '<div class="note">以上为模拟场景。留白无法从手机背面看出你在做什么。</div>' +
        btn('close', '返回', 'btn'),
    );
  if (key == 'help')
    return modal(
      '示例指令',
      '<p class="small">点击下列短句，或在对话框中原样输入。演示只执行列出的指令，不进行自由对话。</p>' +
        examples.map(([a, t]) => setting(t, '', btn(a, '试试', 'plain', '试试「' + t + '」'))).join(''),
    );
  if (key == 'reset' || key == 'remove')
    return modal(
      key == 'reset' ? '重新开始演示？' : '删除已保存的下一步？',
      '<p class="small">' +
        (key == 'reset' ? '清除本次模拟记录和设置，恢复初始场景。' : '只删除本次预览中的进度。') +
        '</p><div class="footer">' +
        btn('close', '取消') +
        btn(key + 'Ok', '确认', 'btn') +
        '</div>',
    );
  if (key == 'save' || key == 'edit') return edit(key == 'save');
  if (key == 'sample') {
    $('val').value = '核对表 2 的单位，再检查图 3 的横轴';
    $('val').focus();
    return;
  }
  if (['pref', 'cam', 'preview', 'boxes', 'freeze'].includes(key)) {
    s[key] = !s[key];
    if (key == 'cam') {
      s.guide = 0;
      s.held = false;
      s.until = 0;
      s.mode = 'focus';
      s.paused = false;
      add('模拟感知' + (s.cam ? '开启' : '关闭'), '不采集真实画面');
    }
    if (key == 'pref') {
      if (s.mode == 'offer' || s.mode == 'delay') s.mode = 'focus';
      add('更新阅读偏好', s.pref ? '先询问保存进度' : '先询问收尾时间');
    }
    render();
    if (m.open) act(key == 'freeze' ? 'settings' : 'expand');
    return;
  }
  if (m.open) m.close();
  switch (key) {
    case 'close':
      return;
    case 'resetOk':
      if ($('say')) $('say').value = '';
      setup();
      window.scrollTo(0, 0);
      toast('已恢复初始场景');
      return;
    case 'removeOk':
      s.step = '';
      add('删除进度', '已清除下一步');
      break;
    case 'home':
      tab = 0;
      break;
    case 'logs':
      filter = '全部';
      tab = 3;
      break;
    case 'devices':
      tab = tab == 1 ? 0 : 1;
      break;
    case 'warm':
    case 'brief':
      s.tone = key == 'warm' ? '温和' : '简洁';
      toast('交流风格已更新');
      break;
    case 'allowed':
      s.guide = 0;
      s.permitAt = s.heldAt = s.t;
      return go('allow', 120, '允许查资料', '本人约定', '两分钟内，保持安静');
    case 'extend':
      return go('allow', 120, '允许查资料', '本人约定', '两分钟内，保持安静', s.guide === 2 ? 3 : 0);
    case 'expired':
      s.guide = 0;
      s.permitAt = s.heldAt = s.t - 120;
      return go('ask', 0, '查资料许可到期', '本地规则', '仍在手持手机，询问一次');
    case 'unknown':
      s.cam = true;
      return go('unknown', 0, '画面遮挡', '视觉感知', '证据不足，不作判断');
    case 'clearView':
      return go('focus', 0, '恢复画面', '模拟感知', '恢复观察，重新积累线索');
    case 'check':
      return go('check', 0, '持续持机', '本地规则', '没有登记许可，询问用途');
    case 'think':
      return go('think', 300, '进入思考保护', '本人约定', '五分钟内不主动询问');
    case 'quiet':
      return go('quiet', 0, '本轮勿扰', '本人约定');
    case 'almost':
      return go(
        s.pref ? 'offer' : 'delay',
        0,
        '还差一点',
        '本地规则',
        s.pref ? '按阅读偏好，先询问是否存进度' : '没有启用偏好，先确认时长',
      );
    case 'later':
      return go('later', 300, '五分钟后回访', '本人约定', '到时只问一次');
    case 'rest':
      return go('rest', 0, '开始休息');
    case 'pause':
      return go('pause', 0, '暂停专注');
    case 'resume':
      return go(s.mode == 'rest' ? 'back' : 'focus', 0, s.mode == 'rest' ? '回到任务' : '继续专注');
    case 'down':
      return go('focus', 0, '已放下手机', '本人操作', '结束本次许可，不再追问', s.guide === 2 ? 3 : 0);
    case 'cancel':
      return go(
        'focus',
        0,
        s.mode == 'back' ? '接续任务' : s.mode == 'later' ? '取消回访' : '继续专注',
        '本人操作',
        '本次不再询问',
      );
    case 'fast':
      if (s.until > s.t) {
        s.t = s.until;
        jump();
      }
      return;
  }
  render();
  if (['devices', 'logs', 'home'].includes(key)) window.scrollTo(0, 0);
}
document.addEventListener('click', (e) => {
  let b = e.target.closest('[data-a]');
  if (b) {
    const action = b.dataset.a;
    act(action);
    if (!m.open && !b.isConnected && document.activeElement === document.body) {
      const replacement = [...document.querySelectorAll('#nav button, #main button')].find(
        (node) => node.dataset.a === action,
      );
      replacement?.focus({ preventScroll: true });
    }
  } else if (e.target === m) {
    let b = m.getBoundingClientRect();
    if (e.clientX < b.x || e.clientX > b.right || e.clientY < b.y || e.clientY > b.bottom) m.close();
  }
});
document.addEventListener('submit', (e) => {
  e.preventDefault();
  let f = e.target.id;
  if (f == 'chat') {
    const text = $('say')
      .value.trim()
      .replace(/[。！!？?]$/, '');
    if (!text) return toast('输入示例指令，或直接点选短句。');
    const match = examples.find(([, phrase]) => phrase === text);
    if (!match) return act('help');
    $('say').value = '';
    return act(match[0]);
  }

  let value = $('val').value.trim();
  if (!value) {
    $('val').focus();
    return;
  }
  m.close();
  if (f == 'task') {
    s.task = value;
    add('编辑任务', value);
    render();
    return;
  }
  s.step = value;
  add('保存进度', value);
  if (e.submitter?.value == 'rest') go('rest', 0, '开始休息');
  else {
    if (['offer', 'back', 'due'].includes(s.mode)) go('focus', 0, '进度已保存', '本人操作', s.step);
    else render();
    toast('已记下下一步');
  }
});
setInterval(() => {
  if (document.hidden || s.guide || s.freeze || s.paused || s.mode == 'rest' || m.open) return;
  s.t++;
  if (s.until && s.t >= s.until) {
    let lastTab = tab;
    jump();
    if (lastTab) {
      tab = lastTab;
      render();
    }
    return;
  }
  for (let [n, x] of [
    ['timer', clock(s.t)],
    ['stamp', clock(50400 + s.t)],
    ['duration', s.held ? spanText(s.t - s.heldAt) : '—'],
    ['left', s.mode === 'ask' ? '00:00' : s.until > s.t ? fmt(s.until - s.t) : '—'],
  ])
    if ($(n)) $(n).textContent = x;
  if ($('chart')) $('chart').innerHTML = plot();
}, 1000);
setup();
