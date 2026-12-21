import {i} from './icons.js'
import {setupPad, syncFace} from './media.js'

export const $ = id => document.getElementById(id)
export const esc = x => String(x ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;')
  .replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;')
export const btn = (a, t, c='outline', title='', disabled=false) =>
  `<button type="button" class="${c}" data-a="${esc(a)}" ${title ? `aria-label="${esc(title)}" title="${esc(title)}"` : ''}
    ${disabled ? 'disabled' : ''}>${t}</button>`
export const toggle = (a, t, on, disabled=false) =>
  `<button type="button" class="toggle" role="switch" aria-checked="${!!on}" data-a="${a}"
    ${disabled ? 'disabled' : ''}>${t}<i class="switch"></i></button>`
export const head = (t, r='') => `<div class="line head"><h2>${t}</h2>${r}</div>`
export const setting = (a, b, c='') =>
  `<div class="setting"><div class="grow break"><h3>${a}</h3><p>${b}</p></div>${c}</div>`
export const choose = (a, ic, t, d) => btn(a, `<span class="ico">${i(ic,20)}</span>
  <span class="grow"><b>${t}</b><span class="small">${d}</span></span>${i('right',14)}`,'choice')
export const modes = {idle:'轻量待机', background:'后台陪伴', full:'完整工作台'}
export const sources = {replay:'模拟回放', user:'本人操作', camera:'视觉感知', clock:'本地时钟',
                        windows:'活动统计', board_sim:'板端模拟', board:'板端'}
export const boardStatus = s => s.boardConnected ? '已连接' : '未连接'
export function modelStatus(s) {
  const m=s.model
  if (!m?.configured) return '未接入'
  const mode=m.simulated?'离线替身 · ':''
  if (m.phoneArmed) return m.pending?'正在复核':'已授权一次'
  if (m.phoneEnabled && !m.authorized) return '待单次授权'
  return mode+(!m.connected?'未连接':!m.authorized?'未授权':m.pending?'处理中':'已就绪')
}

const tierNames = {'MiniCPM-V-4.7-1B':'MiniCPM-V 1B 情境复核','MiniCPM-OCR':'MiniCPM-OCR 纸面提取',
                   'MiniCPM-V-4.7-35B-A3B':'MiniCPM-V 35B 纸面提取'}
const actionNames = {ask:'询问', wait:'等待', silent:'静默', offer_bookmark:'建议保存进度',
                     suggest_break:'建议休息', save:'保存进度'}
const visionActions = {wait:'静默', screen_only:'仅屏幕预告', voice_ask:'预告后按条件询问'}
const scenes = {paper_lookup:'对照纸质资料', phone_distraction:'可能分心', working:'任务中', uncertain:'无法判断'}
const resultNames = {pending:'等待返回', valid:'已返回', cancelled:'已取消', timeout:'超时',
  error:'请求失败', invalid_response:'响应无效', stale_or_revoked:'已失效', wrong_task:'任务已变更',
  blocked:'已阻止发送', connection_failed:'未能连接', evidence_changed:'证据已变化',
  '429':'服务限流', rate_limited:'服务限流', too_large:'响应过长', unavailable:'模型不可用',
  camera_off:'相机已关闭', busy:'复核通道忙'}

export function reviewText(r) {
  if (!r) return null
  const name=(r.simulated?'离线替身 · ':'')+(r.phase==='vision'?'35B 持机判断':tierNames[r.model] || r.model)
  const timing=r.latencyMs==null?'':' · '+r.latencyMs+' ms'
  const result=resultNames[r.status] || (r.status?.startsWith('HTTP_')?'服务拒绝':'未知')
  if (r.phase==='vision') {
    const facts=r.scene ? [scenes[r.scene],r.paper_detail && '纸质资料 '+r.paper_detail].filter(Boolean).join(' · ') : result
    const final=r.final ? (r.changed && r.status==='valid'?'改判为':'')+visionActions[r.final]+' '+r.final : ''
    const chain=['本地候选 ask',name+' · '+facts,final].filter(Boolean).join(' → ')
    return {name,timing,result,chain,final}
  }
  const compare=r.comparison==='same'?'一致':r.comparison==='different'?'不同':'无可比建议'
  return {name,timing,result,compare,rule:actionNames[r.rule] || r.rule,advice:actionNames[r.proposal],
    final:actionNames[r.final]}
}
const labels = ['总览','感知与设备','记忆与偏好','事件回放','规则对照']
const short = ['总览','感知','记忆','回放','对照']
const pages = ['overview','devices','memory','events','compare']
const title = (t, a=btn('overview','回到总览'+i('right',15))) =>
  `<div class="bar line"><h1>${t}</h1>${a}</div>`
const pad = n => String(n).padStart(2, '0')
export const clock = (seconds, full=false) => {
  if (seconds == null) return '—'
  const s = Math.max(0, Math.floor(seconds))
  return (s>=3600 || full ? pad(Math.floor(s/3600))+':' : '')+pad(Math.floor(s/60)%60)+':'+pad(s%60)
}
const source = s => s.devices
const restart = btn('reset',i('refresh',16),'icon','重置模拟回放')
const gear = btn('settings',i('gear',17),'icon','工作台设置')

export function put(id, html) {
  const el = $(id)
  if (!el || el.previousHTML === html) return
  const active = el.contains(document.activeElement) ? document.activeElement.dataset.a : ''
  el.innerHTML = html
  el.previousHTML = html
  if (active) [...el.querySelectorAll('button')].find(b => b.dataset.a === active)?.focus({preventScroll:true})
}

export function text(id, value) {
  const el = $(id)
  if (el && el.textContent !== String(value)) el.textContent = value
}

function header(s, ui) {
  const d = s.devices
  const recording = [d.mode === 'camera' && d.label, d.windows && '活动统计',
    s.voice?.recording && (s.voice.starting?'麦克风准备中':'麦克风录音中'),
    s.voice?.enabled && (s.voice.speaking?'正在播报':'语音已开启'),
    s.model?.phoneArmed && modelStatus(s),
    s.model?.visionEnabled && (s.model.visionPending?'35B 判断中':'35B 单帧已启用'),
    d.background && '后台已授权', d.mode === 'sample' && '公开试播'].filter(Boolean)
  const badge = recording.length ? btn('devices', esc(recording.join(' · ')), 'link liveBadge') : ''
  put('tools',badge+btn('mode',`<i class="dot"></i>${s.demo?'模拟回放':'日常专注'}${i('down',13)}`,'online',
    s.demo?'模拟回放 · 切换模式':'日常专注 · 切换模式')+'<i class="divider"></i>'+(s.demo?restart:'')+gear)
  const status = {paused:'已暂停', resting:'休息', active:s.demo?'模拟':'LIVE', ended:'已结束'}[s.status]
  const counts = [status, '', ui.book?.notes?.length || '', s.events || '', '']
  const current = ui.screen === 'sample' ? 'devices' : ui.screen
  put('nav', labels.map((label,j) => btn(pages[j], `<span class="navlong">${label}</span>
    <span class="navshort">${short[j]}</span>${counts[j]?`<em>${counts[j]}</em>`:''}`,
    current === pages[j]?'selected':'')).join(''))
  $('nav').querySelector('.selected')?.setAttribute('aria-current','page')
  const notice = ui.screen !== 'overview' && s.prompt ? esc(s.card.title)+' '+btn('overview','查看并回应','link') :
    d.mode === 'sample' && ui.screen !== 'sample' ? '其他页面正在试播公开样片。'+btn('sample_abort','停止试播','link') :
    d.note && !d.sample && ui.screen !== 'devices' ? esc(d.note) : ''
  $('notice').hidden = !notice
  put('notice',notice)
}

function camera() {
  return `<section class="card pad first">
    ${head('第一视角与场景感知','<div id="boxToggle"></div>')}
    <div id="frameHost">${viewport()}</div>
    <div class="camtools" id="cameraTools"></div>
    <p class="sdesc"><b>视觉摘要　</b><span id="vision"></span></p>
  </section>`
}

function viewport() {
  return `<div class="cam" id="viewport">
    <canvas id="canvas" aria-label="本机实时预览" hidden></canvas>
    <div class="shade" id="shade"></div>
    <div class="hud" id="hud" hidden></div>
    <span class="stamp" id="stamp" hidden></span>
    <button type="button" class="expand" data-a="expand" aria-label="放大画面" id="expand" hidden>${i('expand',16)}</button>
  </div>`
}

function mirror() {
  return `<section class="card pad companion">${head('表情镜像与视线','<span id="mood" class="tiny"></span>')}
    <div class="mirror">
      <div class="face"><svg viewBox="0 0 160 105" id="monitor" aria-label="留白的模拟表情"><g id="eyes"></g></svg></div>
      <div class="gazeBlock">
        <div id="axis" class="axis" role="group" tabindex="0" title="拖动或用方向键调整视线，Home 回中"
          aria-label="调整模拟视线，方向键移动，Home 回中"><i id="pointer"></i></div>
        <div class="line axisRow"><span class="num" id="coords"></span>${btn('center','回中','ghost')}</div>
      </div>
    </div>
    <label class="range flex">屏幕亮度<input id="light" type="range" min="10" max="100" value="85">
      <output id="pct" for="light" class="num"></output></label>
    <div class="line device"><span id="mirrorStatus"></span>${btn('mirrorInfo','说明'+i('right',12),'ghost')}</div>
  </section>`
}

function updateMirror(s) {
  text('mirrorStatus','松果 CAM 模拟镜像 · '+boardStatus(s))
  const sleep = ['paused','resting'].includes(s.status)
  const question = !!s.prompt || ['offer','question','duration'].includes(s.card.kind)
  text('mood', sleep ? s.card.tag : question ? '等待回应' : '安静陪伴')
  const eyes = sleep ?
    '<path d="M47 46q8 10 16 0m34 0q8 10 16 0" fill="none" stroke="white" stroke-width="5" stroke-linecap="round"/>' :
    `<g class="blink" fill="white">${[47,98].map(x => `<rect x="${x}" y="33" width="15" height="${question?24:21}" rx="7.5"/>`).join('')}</g>`
  put('eyes', eyes + `<path d="M69 66q11 ${question?-7:sleep?2:12} 22 0" fill="none" stroke="white" stroke-width="4" stroke-linecap="round"/>`)
  syncFace()
}

function updateCamera(s, ui) {
  const d = s.devices, live = d.mode === 'camera', sample = d.mode === 'sample'
  const wants = live && ui.preview === d.feed
  const locked = s.demo || sample || (s.open && !s.running)
  const authorized = !!s.partner?.owner || live || d.windows || s.voice?.recording || s.voice?.transcribing || s.voice?.speaking
  const waiting = s.demo ? '模拟回放 · 不采集画面' : sample ? '公开样片在发起页播放' :
    !live ? '摄像头已关闭' : !wants ? '已隐藏本页预览' :
      d.frames ? '等待新画面' : '正在加载本地模型'
  const suggestion = s.demo ? btn('events', '查看回放', 'plain') :
    live && !wants ? btn('preview','显示预览','plain') :
    !live && !locked ? btn('camera_on','开启相机','plain') : ''
  put('shade',i(s.demo?'history':'cam',26)+`<span>${waiting}</span>`+suggestion)
  put('boxToggle',toggle('boxes','检测框',live && ui.boxes,!live))
  const other = ui.screen === 'devices' ? btn('overview','回到总览') : btn('devices','设备设置')
  const replay = s.replay
  put('cameraTools', s.demo ?
    btn(replay.free || replay.index === replay.count ? 'reset':'replay_next',
      replay.free || replay.index === replay.count?'重置演示':'下一步','btn')+
    (replay.free || replay.index===replay.count ? btn('events','自由事件') :
      btn(replay.auto?'replay_pause':'replay_play',replay.auto?'暂停播放':'自动播放'))+other :
    btn(live?'preview':'sample',live?(wants?'隐藏预览':'显示预览'):'公开样片','btn','',!live && (s.open || authorized || sample))+
    btn('stop_inputs','停止采集','outline','',!authorized && !sample)+other)
  text('vision',s.demo ? (replay.free?'自由事件 · 仅测试本地规则。':
    `第 ${replay.index} / ${replay.count} 步 · ${replay.next ? '下一步，'+replay.next : '演示结束'}`) :
    live ? (d.frames ? [d.pose, d.hands == null ? '' : '手部 '+d.hands, d.phone].filter(Boolean).join(' · ') : d.inputStatus) :
      d.windows?'仅已开启 Windows 活动统计。':s.open&&!s.running?'恢复任务后可手动开启。':'未采集画面，可使用手动计时。')
  $('expand').hidden = !wants || !d.preview || !!$('modal').open
  $('hud').hidden = $('stamp').hidden = !wants || !d.preview
  put('hud','<i class="dot"></i>'+esc(d.label))
  text('stamp', d.preview ? '#'+d.preview.index : '')
  $('canvas').classList.toggle('place',ui.screen==='devices' && live)
}

const metric = (name,id) => `<div class="metric"><div class="label" id="${id}Label">${name}</div><b id="${id}"></b></div>`
function workspace() {
  return `<section class="card workspace">
    ${head('当前工作空间','<div id="sessionControls" class="flex"></div>')}
    <div class="task flex"><h1 id="taskName"></h1><span class="tag" id="scope"></span></div>
    <div class="status"><strong id="judgment"></strong><span id="basis"></span></div>
    <div class="metrics">${metric('工作时长','timer')+metric('持续持机','duration')+metric('待提醒','left')+metric('干预等级','level')}</div>
    <div id="chart" class="chart" title="近 60 秒 · 灰色虚线表示未知，实线高位表示有效，低位表示未生效"></div>
    <div class="actrow flex" id="actions"></div>
  </section>`
}

function timeline() {
  return `<section class="card timeline">${head('决策记录',btn('events','查看全部'+i('right',13),'ghost'))}
    <div id="recent"></div></section>`
}
function chat() {
  return `<section class="card chat">${head('对话与约定',
    '<div class="seg"><div id="pushToTalk" class="seg"></div>'+btn('help','指令帮助','ghost')+'</div>')}
    <div class="suggests flex" id="quick"></div>
    <form class="field" id="chat"><input id="say" autocomplete="off" maxlength="240" spellcheck="false"
      placeholder="输入约定，或告诉留白下一步做什么" aria-label="和留白对话">
      <button class="btn" aria-label="发送">发送</button></form>
    <div class="small break" id="voiceResult" role="status"></div>
  </section>`
}

function voiceControls(s, ui) {
  const v=s.voice
  if (!v || s.demo) {
    put('pushToTalk','')
    put('voiceResult','')
    return
  }
  const busy=v.recording || v.transcribing
  const own=busy && v.owner===ui.tab
  const hint=!busy ? '本机识别并执行 · 最长 8 秒' : !own ? '其他页面正在使用语音输入' :
    v.starting ? '正在准备，请稍候' : v.recording ? '请说话 · 最长 8 秒' : '正在本机转写'
  const action=own ? (v.recording?btn('listen_stop','停止说话','quick danger'):'')+
    btn('listen_cancel','放弃','ghost') : btn('listen_start',i('wave',15)+'开始说话','quick','',busy)
  put('pushToTalk',s.running?`<span class="tiny" role="status">${hint}</span>`+action:'')
  const heard=ui.heard
  const echo=heard ? (heard.text ? `转写原文「${esc(heard.text)}」 ` : '转写为空。')+
    esc(heard.message || (heard.ok?'已执行。':'请改用文字或按钮。'))+
    (heard.text?btn('voice_fill','填入原文','link'):'') : ''
  put('voiceResult',[echo,esc(v.error)].filter(Boolean).join('<br>'))
}

function taskForm(s, ui) {
  return `<section class="card workspace startPanel">
    ${head('当前工作空间',btn('memory','恢复进度'+i('right',13),'link'))}
    <h1>这次想完成什么？</h1>
    <form id="start" autocomplete="off">
      <label for="goal" class="sr">本轮任务名</label>
      <div class="field"><input id="goal" required maxlength="96" spellcheck="false"
        placeholder="写下这次要做的一件事" value="${esc(ui.goal ?? '')}">${btn('example','填入报告示例','ghost')}</div>
      <fieldset class="taskTypes"><legend>任务类型</legend>
        ${['报告','阅读','编程','其他'].map(t => `<label><input type="radio" name="category" value="${t}"
          ${t === (ui.category || '报告') ? 'checked' : ''}><span>${t}</span></label>`).join('')}
      </fieldset>
      <label class="check"><input type="checkbox" id="allow" ${ui.allow!==false?'checked':''}>允许查一次资料，限 2 分钟</label>
      <div class="line barStart"><button class="btn" type="submit" id="startButton">开始${s.demo?'模拟':'专注'}${i('play',14)}</button>
        <span class="tiny">${s.demo?'使用虚拟时间和独立内存库':'真实计时 · 可不开启感知'}</span>
      </div>
    </form>
  </section>`
}

export function summary(s) {
  const a = s.summary
  return `<section class="card pad result">${head('本轮小结','<span class="tiny">'+esc(s.scope)+'</span>')}
    <h3 class="break">${esc(s.task)}</h3><div class="summary">
      ${[['工作计时', clock(a.active_s,true)],['屏幕询问',a.reminders],['确认有用',a.useful],
        ['确认误扰',a.unwanted],['未评价',a.unconfirmed],['确认回到任务',a.recovered]].map(([k,v]) =>
        `<div><div class="label">${k}</div><b class="num">${v}</b></div>`).join('')}
    </div><p class="small">本轮主动播报 ${a.voice_count ?? 0} 次，试听不计入。${a.quiet_returns?'预告期内放下手机 '+a.quiet_returns+' 次（无声拉回）。':''}放下手机不计入回到任务。</p></section>`
}

function homepage(s, ui) {
  const ended = s.status === 'ended'
  const detail = s.open ? workspace()+timeline()+chat() : (ended ? summary(s) : '')+taskForm(s,ui)+
    (ended ? timeline() : `<section class="card pad guide">${head('开始之前')}
    ${choose('mode','history','看看模拟回放','用 12 步示例体验许可到期、取消回访和一次接续。')}
    ${choose('sample','play','试播公开样片','在本机逐帧分析已校验的视频，不开启摄像头。')}
    ${choose('devices','shield','决定允许哪些输入','相机、活动统计与后台陪伴分别授权，随时可停止。')}</section>`)
  return `<div class="grid"><div class="stack">${camera()+mirror()}</div><div class="stack">${detail}</div></div>`
}

function rowsHTML(rows) {
  return rows.map(e => {
    const r=reviewText(e.review)
    const comparison=e.review?.comparison?'与本地规则'+r.compare:r?.compare
    const review=r?`<small class="reviewLine">${esc(r.chain ? r.chain+r.timing : r.name+' · '+r.result+r.timing+' · '+comparison)}</small>`:''
    const basis=e.basis==='minicpm'?'MiniCPM 复核':e.basis==='simulated_response'?'模拟响应':'本地规则'
    return btn('entry:'+e.id, `<time>${esc(e.time)}</time>
      <span class="description"><b>${esc(e.title)}</b><span>${esc(e.text)}${review}</span></span>
      <span class="tag">${sources[e.source] ? sources[e.source]+' · ' : ''}${basis}</span>${i('right',15)}`,'entry')
  }).join('') ||
    '<p class="note">本轮暂无此类事件。</p>'
}

function track(values,y,color) {
  let out = '', start = 0
  for (let j=1; j<=values.length; j++) {
    if (values[j]===values[start]) continue
    const a = start*10, w = (j-start)*10, val = values[start]
    if (val < 0) {
      out += `<path d="M${a} ${y-6}h${w}" stroke="#a5acbb" stroke-width="1.4" stroke-dasharray="3 4"/>`
    } else {
      const stroke = val === 2 && y === 21 ? '#805811' : color
      if (val) out += `<rect x="${a}" y="${y-14}" width="${w}" height="14" fill="${stroke}" opacity=".08"/>`
      const transition = start && values[start-1] >= 0 && !!val !== !!values[start-1]
      out += `<path d="M${a} ${y-(val?14:0)}h${w}${transition ? `M${a} ${y}v-14` : ''}" stroke="${stroke}"
        stroke-width="1.5" vector-effect="non-scaling-stroke"/>`
    }
    start = j
  }
  return out
}

function plot(s,ui) {
  if (!s.timeline || ui.charts === false) {
    return `<div class="pausedChart">${s.resources.level?'图表因降载暂停':'近 60 秒时间轴已暂停'}
      ${s.resources.level?'':btn('charts','显示时间轴','link')}</div>`
  }
  return `<button class="chartlabels" data-a="chartInfo" aria-label="时间轴图例">
    <span>${s.manual?'手动计时':'持续持机'}</span><span>${s.due!=null?'预约等待':s.quiet!=null?'思考保护':'许可 / 保护'}</span></button>
    <div class="plot"><svg viewBox="0 0 600 62" preserveAspectRatio="none" role="img"
      aria-label="近 60 秒，灰色虚线为未知，实线高位为有效">
      <path d="M0 0v60 M150 0v60 M300 0v60 M450 0v60 M600 0v60" fill="none" stroke="#d9deea" stroke-dasharray="2 3"/>
      ${track(s.timeline[0],21,'#343a4a')+track(s.timeline[1],52,'#2548d3')}
      </svg><div class="line num">${[60,45,30,15,0].map(n => `<span>${n?'-'+n+'s':'现在'}</span>`).join('')}</div></div>`
}

function actions(s) {
  const options = []
  if (s.status === 'paused') options.push(['resume','继续本轮'])
  else if (s.status === 'resting') options.push(['return','我回来了'])
  else if (s.dnd) options.push(['dnd_off','关闭本轮勿扰'])
  else if (s.quiet != null) options.push(['cancel',s.due != null ? '取消回访' : '结束静默'])
  else if (['question','duration','offer'].includes(s.card.kind)) {
    if (s.card.kind==='offer') options.push(['save','先存进度'])
    options.push(['later:120','再给我两分钟'],['decline','这次不用'])
  } else if (s.open) {
    if (s.card.kind==='phone') options.push(['allow','还在查资料'],['decline','这次不用'])
    if (s.manual || s.held!=null || s.permission!=null || s.card.kind==='phone')
      options.push(['phone_down','我已放下手机'])
    else if (s.reliable && s.present && !s.prompt) options.push(['phone_start','开始用手机'])
  }
  if (s.running && s.lastPrompt && !s.rated && (s.prompt || !options.length || s.card.kind==='quiet')) {
    options.push(['helpful','有帮助'],['error','误判了'])
  }
  if (s.running && s.lastPrompt && !s.recovered && !s.prompt) options.push(['recovered','我已回到任务'])
  return options.map(([a,t],j) => btn(a,t,j || !s.prompt?'outline':'btn')).join('') +
    btn('why','决策依据'+i('right',13),'link')
}

function updateSpace(s,ui) {
  const active = s.running
  put('sessionControls',
    btn('agreement','本轮约定','ghost')+
    (active ? btn('pause',i('pause',13)+'暂停','ghost') : '')+
    btn('endMenu','结束','ghost'))
  text('taskName',s.task)
  text('scope',s.scope)
  text('judgment',s.card.title)
  text('basis',s.card.detail)
  text('timer',clock(s.summary.active_s,true))
  text('durationLabel',s.manual?'手动用机':'持续持机')
  text('duration',clock(s.held))
  text('leftLabel',s.due!=null?'回访倒计时':s.quiet!=null?'保护剩余':s.permission!=null?'查资料剩余':s.allowance?'可查一次':'待提醒')
  text('left',clock(s.quiet ?? s.permission ?? (s.allowance?120:null)))
  put('level',`L${s.level}<small>${s.level===2?'提示':s.level===3?'语音':s.level===4?'确认':'静默'}</small>`)
  put('chart',plot(s,ui))
  put('actions',actions(s))
  const quick = active ?
    [['almost','还差一点'],['later:300','五分钟后再问'],['think','我在思考'],['save','存进度'],['rest','休息一下']] :
    [['save','存进度'],[s.status==='paused'?'resume':'return',s.status==='paused'?'继续工作':'我回来了']]
  put('quick',quick.map(([a,t]) => btn(a,t,'quick')).join(''))
  voiceControls(s,ui)
}

function devicePage() {
  return title('感知与设备',btn('sample','公开样片'+i('play',14)))+
    `<div class="grid"><div class="stack">${camera()+mirror()}</div>
    <div class="stack"><section class="card pad" id="permissions"></section>
    <section class="card pad" id="calibration"></section>
    <section class="card pad" id="capabilities"></section></div></div>`
}

function deviceState(s) {
  const armed=s.model?.phoneArmed
  const vision=!!s.model?.visionEnabled
  const ready=s.model?.phoneEnabled && !s.demo
  const canArm=!vision && s.running && s.devices.mode==='camera' && !s.protected && s.reliable &&
    !s.prompt && !s.manual && !s.allowance && !s.model?.phoneProcessed && s.permission==null
  const access=armed ? btn('model_off','撤销复核','outline danger') :
    ready ? btn('model_once','单次文字复核','outline','',!canArm) : btn('compare','规则对照','link')
  const note=vision?'。持机视觉判断开启时，不能同时授权文字复核。':armed?'。可撤销待处理的复核。':ready?
    '。开始任务并单独开启相机，在无许可、无静默时可授权一次。':'。默认使用本地规则。'
  const v=s.voice || {}
  const speech=v.error ? esc(v.error) : !s.running || s.demo ? '开始日常任务后可开启。' :
    v.enabled ? `本轮主动播报 ${s.summary.voice_count ?? 0} 次。同类提醒至少间隔 10 分钟。` :
    '本轮默认关闭。开启后可试听，不会开启麦克风。'
  put('capabilities',`${head('其他能力')}
      ${setting('语音播报',speech,
        '<div class="seg">'+btn('voice_test',v.speaking?'播报中':'试听一句','outline','',
          !v.enabled || !s.running || s.protected || !s.reliable || s.permission>0 || v.speaking || v.recording || v.transcribing)+
        toggle(v.enabled?'voice_off':'voice_on','播报',v.enabled,!v.enabled && (!s.running || s.demo))+'</div>')}
      ${setting('按键说话','在总览的「对话与约定」点击开始说话，最长 8 秒。音频只在本机内存中处理，停止后尝试执行指令。')}
      ${setting('MiniCPM-V 文字复核',modelStatus(s)+note,access)}
      ${setting('MiniCPM-V 语音伙伴',s.partner?.owner?'本轮事件可唤醒 · 关麦断开可撤权。':'点顶部语音或桌面伙伴的小脸开始。本地转写，向 MAP 发送文本和任务状态，明确要求看桌面时发送单帧。')}
      ${setting('松果 CAM',boardStatus(s)+'。视线和亮度仅控制本页的模拟镜像。')}`)
  const d = source(s), active = d.mode==='camera', blocked = s.demo || d.mode==='sample' || s.open&&!s.running
  const visionNote=armed?'请先撤销单次文字复核。':!active || !s.running?'请先开始日常任务并开启相机。':
    s.model?.visionPending?'正在判断，可随时关闭。':s.allowance || s.permission>0?'查资料许可生效时不发图。':
    vision?'本轮已开启。关闭相机或切换任务后重置。':'默认关闭。'
  put('permissions',head('输入与权限',btn('stop_inputs','停止采集','outline danger','',
    !d.mode&&!d.windows&&!v.recording&&!v.transcribing&&!v.speaking&&!s.partner?.owner))+
    (s.demo?'<p class="note">模拟回放不会开启设备。切换到日常专注后可单独授权。</p>':'')+
    setting(esc(d.label),active ? '隐藏预览后仍会本机分析。主动要求看图和单独授权的持机判断仍可发送单帧。' : '默认关闭。可在工作台或语音中明确开启。',
      toggle('camera','相机',active,blocked&&!active))+
    setting('持机视觉判断（35B 单帧）',visionNote+'启用后，每段连续持机满 10 秒且无许可时，向 MAP 35B 发送 1 帧画面、任务类型和约定摘要。画面不落盘，语音需另开。',
      toggle('phone_vision','视觉判断',vision,!vision && (s.demo || !s.running || !active || armed)))+
    setting('Windows 活动统计',d.windows?esc(d.activity):'日常任务运行时可单独开启，只显示应用大类、空闲和切换次数。',
      toggle('windows','活动',d.windows,blocked||!s.running))+
    setting('后台陪伴','页面隐藏时允许已开启的相机、活动统计和播报继续。桌面伙伴可独立通话，隐藏控制台后继续感知仍需授权。',
      toggle('background','后台',d.background,blocked&&!d.background)))
  const [front, writing, dock] = d.calibrated
  put('calibration',head('本次校准',btn('cal_reset','重置校准','ghost','',!active))+
    `<p class="sdesc">请保持单人入镜、面部清晰。每个姿势等满 3 次分析再点对应按钮，通常约 3 秒，二级降载时约 6 秒。</p>
    <div class="actrow flex">
      ${btn('calibrate:screen',(front?'已记录 · ':'')+'看屏幕','outline','',!active)}
      ${btn('calibrate:notebook',(writing?'已记录 · ':'')+'低头写字','outline','',!active)}
    </div>`+
    setting('手机放置区 · '+(dock?'已设置':'未设置'),'在本页预览中点击手机平时放置的位置。黄色为放置区，绿色为最近一次分析的手机框。',
      btn('dockCenter','设在画面中央','link','',!active||!d.preview))+
    `<p class="sdesc">输入诊断　${active?esc(d.inputStatus)+' · '+d.frames+' 帧 · '+(d.ms==null?'耗时待测':d.ms+' ms'):'视觉未开启'}</p>
    ${d.note?`<p class="note">${esc(d.note)}</p>`:''}`)
}

function memoryPage() {
  return title('记忆与偏好')+`<section id="temporary" class="card pad"></section>
    <section id="prefs" class="card pad"></section><section id="notes" class="card pad"></section>`
}

function memoryState(s,ui) {
  put('temporary',head('本轮约定',s.open ? btn('agreement','调整约定','link') : '')+
    (s.open?setting(esc(s.task),esc([s.scope,s.phoneLabel,s.countdown].join(' · ')),
      s.due!=null||s.quiet!=null?btn('cancel',s.due!=null?'取消回访':'结束静默'):'') :
      '<p class="small">当前没有进行中的任务。</p>'))
  const b = ui.book
  if (!b?.loaded) {
    put('prefs','正在读取当前模式的偏好…')
    put('notes','')
    return
  }
  put('prefs',head('说“还差一点”时，先问要不要存进度')+
    '<p class="small">按任务类型独立生效。明确说出时间时优先按时间处理，撤销当前任务的偏好会同时撤销待提醒。</p>'+
    `<div class="prefs">${Object.entries(b.prefs).map(([k,v]) => toggle('pref:'+k,k,v)).join('')}</div>`)
  const title = head('保存的下一步 · '+b.notes.length,btn('clear','清空进度与偏好','ghost danger'))
  const info = `<p class="small">${s.demo?'仅保存在本次模拟中，切换或重置后清除。':'保存在本机。同名、同类型任务恢复时只提示一次。'}</p>`
  put('notes', title+info+(b.notes.map(([scope,task,step,shown],j) =>
    setting(esc(scope)+'　'+esc(task),`${esc(step)}<br><span class="tiny">${shown===2?'已完成':shown?'已提示':'待接续'}</span>`,
      `<div class="seg">${shown===2?'':btn('restore:'+j,'继续')}${btn('edit:'+j,'修改','ghost')+btn('remove:'+j,'删除','ghost danger')}</div>`)
  ).join('') || '<p class="note">还没有保存的下一步。</p>'))
}

function replayState(s,ui) {
  const r = s.replay
  if (r) {
    const off = r.free || !r.next || !s.open
    const group = ui.history?.menu || []
    let index = 0
    put('demo',head('引导演示 · '+r.index+' / '+r.count,btn('reset','重置演示','ghost'))+
      `<p class="sdesc">${r.free?'已切换到自由测试，重置后可重新跟随引导。':r.next?'下一步　'+esc(r.next):'演示已结束。'}
      模拟时钟 ${clock(s.now,true)}，仅使用内存中的模拟进度。</p>
      <div class="actrow flex">${btn(r.auto?'replay_pause':'replay_play',r.auto?'暂停播放':'自动播放','btn','',off)}
      ${btn('replay_next','下一步','outline','',off)}${btn('overview','回到总览','link')}</div>`)
    put('free',head('自由事件')+
      '<p class="small">选择事件会暂停引导演示。快进只推进时间，不补造持机证据。</p>'+
      group.map(([name,items])=>setting(name,'',`<div class="seg">${items.map(label=>
        btn('inject:'+index++,esc(label),'outline','',!s.running)).join('')}</div>`)).join('')+
      setting('快进','',`<div class="seg">${[10,120,300].map(n=>btn('skip:'+n,n===10?'+10 秒':'+'+n/60+' 分钟','outline','',!s.open)).join('')}</div>`))
  } else {
    put('demo',setting('演示与自由事件','切换会结束当前日常会话，已存进度仍在本机。',btn('mode','进入模拟回放','btn')))
  }
  const rows = ui.history?.rows || []
  const filters = ['all',...new Set(rows.map(e=>e.source))]
  if (!filters.includes(ui.filter)) ui.filter = 'all'
  put('filters',filters.map(key=>btn('filter:'+key,key==='all'?'全部':sources[key],key===ui.filter?'selected':'')).join(''))
  put('eventRows',rowsHTML(rows.filter(e=> ui.filter==='all'||e.source===ui.filter)))
}

function eventPage(s) {
  return title('事件回放')+`<section id="demo" class="card pad"></section>
    ${s.demo?'<section id="free" class="card pad"></section>':''}
    <section class="card pad">${head('本轮事件','<span class="tiny">最近 800 条 · 点击查看依据</span>')}
    <div class="seg" id="filters"></div><div class="logbox" id="eventRows"></div></section>`
}

function samplePage() {
  return title('公开样片试播',btn('devices','回到设备'+i('right',14)))+
    `<div class="grid"><section class="card pad">
      ${head('公开素材','<span class="tiny">本机分析 · 无音频</span>')}${viewport()}
      <p class="sdesc sampleInfo" id="sampleInfo"></p><div class="flex actrow" id="sampleTools"></div>
    </section><section class="card pad" id="sampleResults"></section></div>`
}

function sampleState(s,ui) {
  const d=s.devices, r=d.sample, playing=d.mode==='sample', owner=d.sampleOwner===ui.tab
  const ready = !s.demo && !s.open && !d.windows && !d.mode
  const label = playing ? owner?'等待样片画面':'正在其他页面播放' :
    r?.status==='complete'?'试播完成':r?'试播中止':'尚未播放'
  put('shade', i('play',26)+esc(label))
  $('canvas').setAttribute('aria-label','已校验的公开样片')
  text('sampleInfo',playing ? (owner?'请保持本页可见，隐藏或断开会中止试播。':'仅发起试播的页面显示画面。') :
    !ready?'请先切到日常模式，结束当前任务并关闭其他输入。': r?.message || '仅播放经校验的本地公开素材，不开启摄像头。')
  put('sampleTools',playing?btn('sample_abort','停止试播','btn'):
    btn('sample_start',r?'重新播放':'开始试播','btn','',!ready)+btn('mode',s.demo?'切换到日常':'转模拟回放'))
  const names = ['手持候选','仅见手机','无法判断','未见手机']
  put('sampleResults',head(r&&!playing?'试播结果':'逐帧分析',r?`<span class="tag">已展示 ${r.rendered} / 45 帧</span>`:'')+
    (r?`<p class="small">已接收 ${r.frames.length} 帧 · 最长连续手持候选 ${r.longest.toFixed(2)} 秒</p>
    <div class="sampleStrip" aria-label="逐帧结果，按媒体时间排列">
      ${r.frames.map(([t,v])=>`<span class="sample${v}" title="${t.toFixed(3)} 秒 · ${names[v]}"></span>`).join('')}
    </div><div class="line tiny"><span>0 秒</span><span>${r.frames.at(-1)?.[0].toFixed(2)??'—'} 秒</span></div>
    ${names.map((name,j)=>setting(`<i class="dot sample${j}"></i>　${name}`,'',r.counts[j]+' 帧')).join('')}
    ${!playing?`<p class="note">${esc(r.message)}</p>`:''}` :
    '<p class="small">按媒体时间顺序处理 45 帧。逐帧核对浏览器绘制结果，较慢的电脑可能需要更长时间。</p>')+
    '<p class="sdesc sampleInfo">仅用于检查处理流程。样片不会写入日常事件或个人进度，候选状态不能说明使用手机的目的。</p>')
}

function resourceLine(s,ui) {
  const r=s.resources, d=s.devices, p=r.same_source ? r.sample : null
  const cpu = x => x==null?'待测':x.toFixed(2)+'%'
  const mem = x => x==null?'待测':x.toFixed(1)+' MiB'
  const fps = !d.mode?'不适用':r.fps==null?'待测':r.fps.toFixed(2)
  $('bottom').hidden=false
  const label = modes[r.requested]+(r.level?' · 降载 '+r.level:r.warning?' · 系统预警':'')
  put('resource',[label,'CPU '+cpu(p?.cpu),'私有工作集 '+mem(p?.ws),'分析 FPS '+fps,
    'API '+(s.summary.model_calls ?? '待测')+(s.partner?.calls?' · 双工 '+s.partner.calls:''),'松果 CAM '+boardStatus(s)].map(t=>`<span>${esc(t)}</span>`).join('')+i('down',13))
  $('resource').setAttribute('aria-expanded',!!ui.resources)
  $('diagnostics').hidden = !ui.resources
  if (!ui.resources) return
  const part = (name,key) => setting(name,'',p?.parts[key] ?
    `${cpu(p.parts[key].cpu)}　${mem(p.parts[key].ws)}` : key==='vision'&&!d.mode?'不适用':'待测')
  const actual = [d.mode==='camera'?d.label:d.mode==='sample'?'公开样片':'无视觉',d.windows?'活动统计':'',
    d.encoding?'预览编码中':'预览关闭',d.charts?'图表开启':'图表暂停'].filter(Boolean)
  const graph = r.trend.length>1 && d.charts ? `<div class="sparks">${['CPU','私有工作集'].map((name,j)=>{
    const values=r.trend.map(v=>v[j]).filter(v=>v!=null)
    const max=Math.max(.01,...values)
    return `<div><span class="tiny">${name} · 峰值 ${j?mem(max):cpu(max)}</span>
      <svg viewBox="0 0 300 44" preserveAspectRatio="none" role="img" aria-label="${name} 趋势">
        <polyline fill="none" stroke="#2444ce" vector-effect="non-scaling-stroke" stroke-width="1.5"
        points="${values.map((v,k)=>`${k*300/Math.max(1,values.length-1)},${42-40*v/max}`).join(' ')}"/>
      </svg></div>`}).join('')}</div>` : ''
  put('diagnostics',head('资源与运行状态',toggle('charts','时间轴与趋势',ui.charts!==false && (ui.charts||d.charts)))+
    `<p class="small">请求档位　${modes[r.requested]}　　当前运行　${esc(actual.join(' · '))}</p>
    <p class="note">${r.effect}　${esc(r.reason)}　${r.level===3?'请在余量恢复后手动重开。':'系统退出预警且助手连续 60 秒在预算内，每次恢复一级。'}</p>`+
    (d.mode==='camera'?'<p class="small">查看预览时目标为 6 FPS。视觉分析通常每秒 1 次，出现手机候选或持续持机时每秒 2 次，二级降载时每 2 秒 1 次。</p>':'')+
    (r.warning?'<p class="small">可用内存低于 768 MiB 或系统提交达到 95%。连续两次可用内存低于 450 MiB，或提交超过 97% 持续 30 秒，才会触发运行期内存保护停采。</p>':'')+
    part('业务后端','backend')+part('视觉子进程','vision')+
    setting('系统余量','可用物理内存与系统提交占比',mem(r.sample?.available_mib)+'　'+cpu(r.sample?.commit_pct))+
    setting('本档峰值与平均 CPU','单点峰值和滚动 60 秒均值',mem(r.peak||null)+'　'+cpu(r.average))+
    graph+`<p class="sdesc">每 5 秒采样。日常读数仅含助手进程，整体验收另计浏览器增量。趋势最多保留 60 个开启期间的采样点。</p>
    ${r.events.length?`<details><summary>近期降载变化</summary>${r.events.map(e=>`<p>第 ${e.before} 档持续 ${e.duration.toFixed(1)} 秒后进入第 ${e.level} 档 · ${esc(e.reason)} · ${esc(e.effect)}</p>`).join('')}</details>`:''}`)
}

export function render(s,ui) {
  const key = [ui.screen, s.epoch, s.open?'active':s.status].join('/')
  header(s,ui)
  if (ui.mounted !== key) {
    ui.mounted = key
    const view = {overview:homepage,devices:devicePage,memory:memoryPage,events:eventPage,sample:samplePage}[ui.screen]
    $('screen').className = ui.screen==='overview'?'':'subpage'
    $('screen').innerHTML = view(s,ui)
    setupPad()
    $('say') && ($('say').value=ui.draft || '')
  }
  if ($('cameraTools')) { updateCamera(s,ui); updateMirror(s) }
  if ($('recent')) put('recent',rowsHTML(s.recent))
  if ($('taskName')) updateSpace(s,ui)
  if (ui.screen==='memory') memoryState(s,ui)
  if (ui.screen==='events') replayState(s,ui)
  if (ui.screen==='devices') deviceState(s)
  if (ui.screen==='sample') sampleState(s,ui)
  resourceLine(s,ui)
}
