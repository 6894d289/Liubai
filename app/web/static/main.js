import {partnerUI} from './partner.js'
import {createCompanion} from './companion.js'
import {$, btn, render, esc} from './ui.js'
import {center, coordinates, Frames} from './media.js'
import {close, details, dialog, draft, evidence, confirmBox, toast} from './dialogs.js'

const ui = {tab:crypto.randomUUID(), screen:'overview', preview:'', boxes:true, charts:null,
  resources:false, filter:'all', draft:'', mounted:'', allow:true}
const ticket = location.hash.slice(1)
if (ticket) history.replaceState(null, '', location.pathname)
let state, csrf, stream, connected=false, ended=false, failures=0, order=0
let retry, heartbeat, prompt, confirmAction, edit, pending=false, booting=false
let visibilityGeneration=0, listening
let historyPending=false, bookPending=false, previousView=''
const partner = document.createElement && partnerUI(ui.tab,()=>csrf,send,createCompanion)
const frames = new Frames(ui.tab, post, sample => {
  if (sample && state?.devices?.sampleOwner===ui.tab) {
    send('sample_abort').catch(error)
    toast('未能展示该帧，试播已中止。')
  }
})
const urgent = new Set(['partner_off','stop_inputs','model_off','stop','finish','exit','pause','rest','cancel','think','camera_off',
                         'windows_off','background_off','sample_abort','dnd_on','voice_off','listen_stop','listen_cancel'])
const pausePaint = () => new Promise(resolve=>requestAnimationFrame(resolve))
const error = e => { if (!ended) toast(e.message || '本机工作台未响应，请检查连接。') }

async function get(path) {
  const r = await fetch(path,{cache:'no-store'})
  if (!r.ok) throw new Error('连接凭据已失效，请再次运行 web.cmd。')
  if (path==='state') csrf=r.headers.get('X-Liubai')
  return r.json()
}

async function post(data, keepalive=false) {
  const r = await fetch('command',{method:'POST',headers:{'X-Liubai':csrf,'Content-Type':'application/json'},
    body:JSON.stringify({tab:ui.tab,...data}),cache:'no-store',keepalive})
  const answer = await r.json().catch(()=>({}))
  if (!r.ok) throw Object.assign(new Error(answer.error || '此操作已失效，请核对当前状态。'), {status:r.status})
  return answer
}

function subscription(visible) {
  const onScreen = !document.hidden && ['overview','devices'].includes(ui.screen)
  const auto = ui.screen==='overview' && state.open && (state.demo || state.devices.mode==='camera' || state.manual)
  const chart = visible && !document.hidden && (ui.screen==='overview' && state.open || ui.resources)
    && (ui.charts ?? (auto || ui.resources))
  return {visible,screen:ui.screen,preview:visible&&onScreen?ui.preview:'',chart:!!chart}
}

async function view(visible=!document.hidden, force=false, opening=false) {
  if ((!connected && !opening) || ended || !state) return
  const channel=stream
  const config = subscription(visible)
  const sig = JSON.stringify(config)
  if (!force && sig===previousView) return
  previousView=sig
  try {
    await post({op:'view',order:++order,...config},!visible)
  } catch {
    if (channel!==stream) return
    if (previousView===sig) previousView=''
    // An already-open event stream can still receive while new HTTP requests fail.
    // Treat a lost visible lease as a disconnect, even if EventSource reports OPEN.
    if (visible || opening) disconnect(channel)
  }
}

function stop(message='助手已退出。再次运行 web.cmd 可重新打开。') {
  partner?.close()
  ended=true
  connected=false
  clearInterval(heartbeat)
  clearTimeout(retry)
  stream?.close()
  frames.clear()
  close()
  $('tools').replaceChildren()
  $('nav').replaceChildren()
  $('notice').hidden=$('bottom').hidden=$('connection').hidden=true
  $('screen').innerHTML=`<p class="note">${esc(message)}</p>`
  $('screen').dataset.closed='true'
  $('toast').hidden=true
  $('announce').textContent=''
  document.title='留白 · 已关闭'
  state=null
  listening=ui.heard=null
  ui.book=ui.history=ui.draft=ui.goal=edit=confirmAction=null
}

async function loadHistory() {
  if (historyPending || !state) return
  historyPending = true
  try {
    const value=await get('history')
    if (state && value.epoch===state.epoch && value.key===state.historyKey) ui.history=value
  } finally {
    historyPending=false
  }
  paint()
}

async function loadBook() {
  if (bookPending || !state) return
  bookPending=true
  try {
    let data=await get('book')
    const epoch=state?.epoch
    if (!data.loaded || data.epoch!==epoch) {
      await post({op:'load_book',epoch})
      data=await get('book')
    }
    if (state && data.epoch===state.epoch) ui.book=data
  } finally {
    bookPending=false
  }
  paint()
}

function paint() {
  if (ended || !state || document.hidden) return
  const s = state, d=s.devices
  if (ui.preview!==d.feed || !d.mode) ui.preview=''
  if ($('large') && !ui.preview) close()
  render(s,ui)
  $('screen').dataset.seq=s.seq
  $('screen').dataset.status=s.status
  $('screen').dataset.mode=s.demo?'demo':'daily'
  $('screen').dataset.page=ui.screen
  $('screen').dataset.level=s.resources.level
  const sample = d.mode==='sample' && ui.screen==='sample' && d.sampleOwner===ui.tab
  const live = d.mode==='camera' && ui.preview===d.feed && ['devices','overview'].includes(ui.screen)
  frames.update(connected && (sample || live) ? d.preview : null,sample,ui.boxes)
  if (ui.screen==='events' && ui.history?.key!==s.historyKey) loadHistory().catch(error)
  if (ui.screen==='memory' && (!ui.book || ui.book.version<s.bookVersion)) loadBook().catch(error)
  if (s.prompt && prompt!==s.prompt) {
    prompt=s.prompt
    $('announce').textContent=s.card.title
  }
  document.title=(s.prompt?'有一条询问 · ':'')+'留白 · 智能体工作台'
  view().catch(error)
}

function receive(s) {
  if (ended || state && s.seq<=state.seq) return
  if (s.closed) return stop()
  if (!s.open || state?.epoch!==s.epoch) listening=ui.heard=null
  if (state && state.epoch!==s.epoch) {
    frames.clear()
    close()
    Object.assign(ui,{book:null,history:null,filter:'all',draft:'',preview:'',screen:'overview',
      mounted:'',goal:'',category:'报告',allow:true,charts:null})
    confirmAction=edit=null
    prompt=null
  }
  if (state?.open && !s.open) {
    ui.draft=''
    ui.goal=s.demo?'':s.task
    ui.category=s.scope
    ui.allow=true
    if (!s.demo) ui.charts=null
    close()
  }
  if (!state && s.sampleBoot) ui.screen='sample'
  state=s
  partner?.update(s,connected)
  paint()
  readVoice().catch(error)
}

function sayResult(answer) {
  if (answer.dialog==='draft') bookmark({step:answer.step})
  else if (answer.dialog==='pref') preference(answer.scope,answer.enable)
}

async function readVoice() {
  // Only the initiating page receives this token. No transcript in SSE or history.
  const request=listening
  if (!request || request.reading || !state?.voice?.hasResult || document.hidden) return
  request.reading=true
  let result
  try {
    result=await post({op:'listen_result',token:request.token,epoch:state.epoch})
  } catch(e) {
    if (request===listening) listening=null
    if ([400,409].includes(e.status)) return
    throw e
  }
  if (request!==listening) return
  listening=null
  if (!result.ok && result.text && $('say') && (!ui.draft || ui.draft===request.prefill))
    $('say').value=ui.draft=result.text
  ui.heard={text:result.text,ok:result.ok,message:result.message}
  paint()
  if (!$('modal').open) sayResult(result)
}

async function send(op,args={},target=state,id=crypto.randomUUID()) {
  if (ended || !target || !connected) throw new Error('请等待工作台重新连接。')
  if (urgent.has(op) && op!=='listen_stop' && op!=='listen_cancel') partner?.stop()
  if (pending && !urgent.has(op) && !(op==='phone_vision' && args.enabled===false))
    throw new Error('正在处理上一项操作。')
  const owns=!pending
  if (owns) {
    pending=true
    $('screen').setAttribute('aria-busy','true')
  }
  try {
    const data = await post({op,args,epoch:target.epoch,version:target.version,id})
    if (op==='exit') { stop(); return data }
    if (!ended && state.seq<data.seq) receive(await get('state'))
    return data
  } catch(e) {
    if (!ended) await get('state').then(receive).catch(()=>{})
    throw e
  } finally {
    if (owns) {
      pending=false
      $('screen').setAttribute('aria-busy','false')
    }
  }
}

async function readySample() {
  if (booting || !connected || ui.screen!=='sample' || document.hidden || !state?.sampleBoot) return
  booting=true
  try {
    await view(true,true)
    await pausePaint()
    await pausePaint()
    if (state?.sampleBoot && ui.screen==='sample' && !document.hidden && $('canvas'))
      await send('sample_start')
  } finally { booting=false }
}

function disconnect(current) {
  if (ended || !current || current!==stream) return
  visibilityGeneration++
  listening=null
  partner?.stop()
  partner?.update(state,false)
  current.close()
  stream=null
  connected=false
  $('screen').dataset.connected='false'
  frames.clear()
  ui.preview=''
  previousView=''
  $('connection').hidden=false
  $('connection').textContent='本机连接已中断，正在重连。预览已关闭。'
  if (++failures>5) return stop('本机连接已结束。请运行 web.cmd 重新进入。')
  retry=setTimeout(connect, Math.min(failures*750,3500))
}

function connect() {
  if (ended) return
  clearTimeout(retry)
  const current = stream = new EventSource('stream?tab='+ui.tab)
  current.onopen = async () => {
    if (stream!==current || ended) return
    await view(!document.hidden,true,true)
    if (stream!==current || ended) return
    try {
      const latest=await get('state')
      if (stream!==current || ended) return
      receive(latest)
    } catch { disconnect(current); return }
    if (ended) return
    connected=true
    partner?.update(state,true)
    $('screen').dataset.connected='true'
    failures=0
    $('connection').hidden=true
    try {
      paint()
      await readySample()
    } catch(e) { error(e) }
  }
  current.onmessage = e => {
    if (current===stream) receive(JSON.parse(e.data))
  }
  current.addEventListener('closing',()=>{ if (current===stream) stop() })
  current.onerror = () => disconnect(current)
}

async function go(screen) {
  close()
  if (ui.screen!==screen) { visibilityGeneration++; listening=null; frames.clear() }
  ui.screen=screen
  ui.filter='all'
  if (!['overview','devices'].includes(screen)) ui.preview=''
  if (screen==='events') ui.history=null
  paint()
  window.scrollTo(0,0)
  await view(!document.hidden,true)
}

const bookOps = new Set(['save','edit','clear','pref','remove','restore','switch','reset'])
const grants = new Set(['camera_on','windows_on','background_on','model_once','phone_vision','voice_on'])

// Remember what was approved. The current command version is read only at submission.
function dialogContext() {
  const {epoch, status, bookVersion, accessVersion, devices} = state
  return {epoch, status, bookVersion, accessVersion, feed:devices.feed,
    windows:devices.windows, background:devices.background, visibilityGeneration}
}

function currentTarget(op, origin) {
  if (!state || origin.epoch!==state.epoch || (op!=='exit' && origin.status!==state.status))
    throw new Error('当前任务状态已改变，请核对后重新操作。')
  if (bookOps.has(op) && origin.bookVersion!==state.bookVersion)
    throw new Error('进度或偏好已在其他操作中更新。请先核对，避免覆盖。')
  const d=state.devices
  if (grants.has(op) && (document.hidden || origin.visibilityGeneration!==visibilityGeneration ||
      origin.accessVersion!==state.accessVersion || origin.feed!==d.feed ||
      origin.windows!==d.windows || origin.background!==d.background))
    throw new Error('页面或输入授权已改变，请重新确认。')
  return state
}

async function submitDialog(op, args, origin, control) {
  const target=currentTarget(op,origin), id=crypto.randomUUID()
  try {
    return await send(op,args,target,id)
  } catch (e) {
    // A newer reminder can race the POST. Only retry an explicit rejection,
    // once, with the same ID and the same still-open, still-applicable dialog.
    if (e.status!==409 || !control.isConnected || !$('modal').open ||
        !state || target.version===state.version) throw e
    return send(op,args,currentTarget(op,origin),id)
  }
}

function confirm(title, description, yes, op, args={}) {
  confirmAction={op,args,origin:dialogContext()}
  confirmBox(title,description,yes)
}

function preference(scope,enable) {
  confirm(enable?'确认这条偏好？':'撤销这条偏好？',
    enable ? `只在「${scope}」任务说“还差一点”时，先问要不要存进度。明确预约仍按约定时间执行。` :
    `恢复「${scope}」任务的默认处理。撤销当前任务的偏好会一起撤销待提醒，保留已存进度。`,
    enable?'确认偏好':'确认撤销','pref',{scope,enable,confirmed:true})
}

function bookmark(entry) {
  edit={origin:dialogContext(),scope:state.scope,task:state.task,step:'',...entry}
  draft(state,edit)
}

async function action(a, button) {
  const [op,value]=a.split(':')
  const s=state
  if (!s || ended) return
  const d=s.devices
  const selected=ui.book?.notes?.[Number(value)]
  if (op==='close') return close()
  if (op==='voice_on') return confirm('开启本轮语音播报？',
    '使用 Windows 本地中文语音。同一提醒只播一次，同类至少间隔 10 分钟。勿扰和静默期间不播报。若已授权后台陪伴，页面隐藏时仍可能播报。此操作不开启麦克风。',
    '确认开启','voice_on',{confirmed:true,access:s.accessVersion})
  if (op==='listen_start') {
    if (document.hidden || ui.screen!=='overview' || s.demo || !s.running) return
    const generation=visibilityGeneration
    const reply=await send(op)
    if (!state?.open || s.epoch!==state.epoch || generation!==visibilityGeneration) return
    listening={token:reply.token,prefill:ui.heard?.ok?null:ui.heard?.text}
    ui.heard=null
    paint()
    return readVoice()
  }
  if (op==='listen_cancel') {
    listening=null
    return send(op)
  }
  if (op==='phone_vision') {
    const args={enabled:!s.model.visionEnabled,access:s.accessVersion,feed:d.feed}
    if (!args.enabled) return send(op,args)
    return confirm('开启持机视觉判断（35B 单帧）？',
      '本轮每段连续持机满 10 秒，且无查资料许可或保护时，向 MAP 35B 发送 1 帧画面、任务类型和约定摘要。画面在内存中处理，不落盘。隐藏预览仍可触发。此开关不开麦，语音询问需另开实时语音伙伴。35B 缺少限免标记时仍可调用，请先核对 MAP 价格。关闭可撤销后续判断，已发送的画面无法收回。',
      '允许单帧判断',op,args)
  }
  if (op==='model_once') {
    confirmAction={op,origin:dialogContext(),args:{scope:s.scope,feed:d.feed,access:s.accessVersion,confirmed:true}}
    return dialog('只复核下一次持机', `<p class="small">仅在连续持机满 10 秒且没有登记许可时，发送一次文字到面壁 MAP 的 MiniCPM-V-4.7-1B。</p>
      <p class="note">将发送「${esc(s.scope)}任务」、下方约定、事件编号、持机时长、手部接触、质量和无许可状态。不会发送画面、任务标题、聊天历史或笔记。</p>
      <label class="small" for="reviewAgreement">本次约定，请勿填写隐私信息</label>
      <input id="reviewAgreement" maxlength="120" autocomplete="off" spellcheck="false" placeholder="例如，这次查单位，给我两分钟">
      <p class="small">只决定这次等待或询问。两分钟计时仍需单独登记。可随时撤销，已发出的请求无法收回。</p>
      <div class="footer">${btn('close','取消')+btn('confirm','授权一次文字复核','btn')}</div>`)
  }
  if (op==='confirm') {
    const approval=confirmAction
    if (!approval || button.disabled) return
    const {op:command,origin}=approval
    const args={...approval.args}
    if (command==='model_once') {
      if (!currentTarget(command, origin).model.phoneEnabled) throw new Error('复核暂不可用。')
      args.agreement=$('reviewAgreement').value.trim()
      if (!args.agreement) return toast('请先写下本次约定。')
    }
    button.disabled=true
    try {
      const reply=await submitDialog(command,args,origin,button)
      if (approval!==confirmAction || !button.isConnected) return
      confirmAction=null
      close()
      if (command==='camera_on' && reply.openedFeed && connected && !document.hidden &&
          origin.visibilityGeneration===visibilityGeneration && origin.epoch===state?.epoch &&
          state.devices.mode==='camera' && state.devices.feed===reply.openedFeed &&
          ['overview','devices'].includes(ui.screen)) {
        ui.preview=reply.openedFeed
        paint()
      }
    } finally {
      button.disabled=false
    }
    return
  }
  if (['overview','devices','memory','events','sample'].includes(op)) return go(op)
  if (['settings','endMenu','agreement','compare','help','mirrorInfo','expand','chartInfo'].includes(op))
    return details(op,s,ui)
  if (op==='mode' || op==='reset') {
    const reset=op==='reset'
    return confirm(reset?'重置模拟回放？':s.demo?'切换到日常专注？':'切换到模拟回放？',
      reset || s.demo?'将结束本轮，清除模拟进度与偏好，撤销临时约定。日常进度会保留。':
      '将结束当前会话、停止所有输入并撤销待提醒。已保存的日常进度留在本机，模拟使用独立内存。',
      reset?'确认重置':'确认切换',reset?'reset':'switch',{demo:!s.demo,confirmed:true})
  }
  if (op==='exit') return confirm('退出助手？','将结束任务、撤销待提醒、释放设备和本机服务。已保存的日常进度保留。','退出助手','exit')
  if (op==='entry' || op==='why') {
    const e=op==='why'?s.recent[0]:[...s.recent,...(ui.history?.rows||[])].find(x=>x.id===value)
    return evidence(e,s,op==='why')
  }
  if (op==='center') return center()
  if (op==='save') {
    const saved=await get('book')
    if (s.epoch!==state?.epoch) return
    if (saved.epoch!==s.epoch || saved.version!==state.bookVersion)
      throw new Error('进度已更新，请重新打开草稿。')
    const note=saved.notes?.find(([scope,name,,shown])=>scope===s.scope&&name===s.task&&shown!==2)
    return bookmark({step:note?.[2]||''})
  }
  if (['pref','clear','restore','edit','remove'].includes(op) &&
      (ui.book?.epoch!==s.epoch || ui.book.version!==s.bookVersion))
    throw new Error('进度或偏好正在更新，请核对后再操作。')
  if (op==='pref') return preference(value,!ui.book.prefs[value])
  if (op==='clear') return confirm('清空进度与偏好？',
    `将永久删除${s.demo?'模拟回放':'日常专注'}内所有进度与偏好，并撤销当前待提醒。`,'确认清除',
    'clear',{confirmed:true})
  if (['restore','edit','remove'].includes(op) && selected) {
    const [scope,task,step]=selected
    if (op==='edit') return bookmark({scope,task,step,editing:true})
    const args={scope,task,confirmed:true}
    if (op==='remove') return confirm('删除这项进度？',`「${task}」的下一步将被永久移除。`,'确认删除',op,args)
    if (s.open || d.mode || d.windows)
      return confirm('接续所选任务？','当前会话和输入将结束，临时许可与回访不带入新任务。','切换任务',op,args)
    return send(op,args,s)
  }
  if (op==='example') {
    const history=await get('history')
    if (!$('goal') || history.epoch!==state?.epoch) return
    $('goal').value=ui.goal=history.example
    ui.category='报告'
    document.querySelector('[name="category"][value="报告"]').checked=true
    $('goal').focus()
    return
  }
  if (op==='fill' || op==='voice_fill') {
    ui.draft=op==='fill'?button.textContent:ui.heard.text
    close()
    $('say').value=ui.draft
    $('say').focus()
    return
  }
  if (op==='filter') { ui.filter=value; return paint() }
  if (op==='resources') {
    const opening=$('modal').open || !ui.resources
    close()
    ui.resources=opening
    paint()
    if (opening) $('diagnostics').scrollIntoView({block:'nearest'})
    return
  }
  if (op==='charts') { close(); ui.charts=!d.charts; return paint() }
  if (op==='boxes') { ui.boxes=!ui.boxes; return paint() }
  if (op==='preview') {
    close()
    if (!d.feed) return
    ui.preview=ui.preview?'':d.feed
    frames.clear()
    paint()
    return view(!document.hidden,true)
  }
  if (op==='camera_on'||op==='camera') {
    if (d.mode==='camera') return send('camera_off')
    return confirm('开启'+d.label+'？',
      '在座、头向、手和手机由本机分析，画面不落盘。仅在语音中明确要求看图，或另行开启持机视觉判断后，才会向 MAP 发送单帧。开启后仅在本页显示预览，可随时隐藏。暂停、休息、结束或停止采集都会释放相机。',
      '开启并预览','camera_on',{confirmed:true})
  }
  if (op==='windows') {
    if (d.windows) return send('windows_off')
    return confirm('允许 Windows 活动统计？','每 5 秒读取空闲时长和前台应用大类。不读取按键、标题或网页内容。',
      '单独开启','windows_on',{confirmed:true})
  }
  if (op==='background') {
    if (d.background) return send('background_off')
    return confirm('允许后台陪伴？','所有页面都隐藏或关闭后，已开启的相机、活动统计和语音播报会继续工作。麦克风不会后台录音。重开 web.cmd 可停止或退出。此操作不会打开设备。',
      '授权后台陪伴','background_on',{confirmed:true})
  }
  if (op==='sample_start') {
    await view(true,true)
    await pausePaint()
    if (!document.hidden && ui.screen==='sample') return send(op,{},s)
    return
  }
  if (op==='calibrate') return send(op,{name:value})
  if (op==='dockCenter') return send('dock',{feed:d.feed,x:.5,y:.5})
  if (op==='inject') return send(op,{index:Number(value)})
  if (op==='skip'||op==='later') return send(op,{seconds:Number(value)})
  close()
  return send(op==='dnd' ? s.dnd?'dnd_off':'dnd_on' : op)
}

document.addEventListener('click',e=>{
  const button=e.target.closest('button[data-a]')
  if (button && !button.disabled) {
    if (e.detail>1 && !urgent.has(button.dataset.a)) return
    action(button.dataset.a,button).catch(error)
  } else if (e.target===$('canvas') && ui.screen==='devices' && state?.devices.mode==='camera') {
    const point=coordinates(e.target,e.clientX,e.clientY)
    if (point) send('dock',{x:point[0],y:point[1],feed:state.devices.feed}).catch(error)
    else toast('请点击画面内的位置。')
  }
})
document.addEventListener('input',e=>{
  if (e.target.id==='say') ui.draft=e.target.value
  if (e.target.id==='goal') ui.goal=e.target.value
  if (e.target.name==='category') ui.category=e.target.value
  if (e.target.id==='allow') ui.allow=e.target.checked
})
document.addEventListener('submit',async e=>{
  e.preventDefault()
  if (pending) return
  const f=e.target
  try {
    if (f.id==='start') {
      await send('start',{task:$('goal').value,scope:f.elements.category.value,allow:$('allow').checked})
    } else if (f.id==='bookmark' && edit) {
      const active=edit
      const {editing,scope,task,origin}=active
      const input=$('step')
      input.readOnly=true
      try {
        await submitDialog(editing?'edit':'save',{step:input.value,scope,task,confirmed:true,
          rest:e.submitter?.value==='rest'},origin,f)
      } finally {
        input.readOnly=false
      }
      if (active!==edit || !f.isConnected) return
      close()
      edit=null
    } else if (f.id==='chat') {
      const input=$('say'), raw=input.value
      if (!raw.trim()) return toast('请输入一句约定。')
      const answer=await send('say',{text:raw})
      if (state?.epoch!==answer.epoch) return
      if (input.value===raw) input.value=ui.draft=''
      sayResult(answer)
    }
  } catch(e) { error(e) }
})

function hide() {
  visibilityGeneration++
  listening=null
  frames.clear()
  ui.preview=''
  partner?.stop()
  view(false,true).catch(()=>{})
}
document.addEventListener('visibilitychange',()=>{
  if (document.hidden) hide()
  else {
    paint()
    view(true,true).then(readySample).catch(error)
  }
})
window.addEventListener('pagehide',()=>{
  partner?.stop()
  view(false,true).catch(()=>{})
  frames.clear()
  clearTimeout(retry)
  stream?.close()
  stream=null
  connected=false
})
window.addEventListener('pageshow',e=>{ if (e.persisted && !ended) connect() })
window.addEventListener('online',()=>{ if (!ended && !stream && !document.hidden) connect() })

async function start() {
  if (ticket) {
    const r=await fetch('enter',{method:'POST',headers:{'Content-Type':'application/json','X-Liubai':ticket},
      body:JSON.stringify({ticket}),cache:'no-store'})
    if (!r.ok) throw new Error('入口已过期，请再次运行 web.cmd。')
  }
  receive(await get('state'))
  connect()
  heartbeat=setInterval(()=>{
    if (!document.hidden && connected) view(true,true).catch(error)
  },2000)
}
start().catch(()=>stop('工作台未连接，请重新运行 web.cmd。'))
