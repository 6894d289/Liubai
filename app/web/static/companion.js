import {i} from './icons.js'

const labels={quiet:'安静陪伴', protected:'思考保护', preview:'等你回应', listening:'正在倾听',
  thinking:'正在连接或思考', speaking:'正在说话', sleep:'暂时休眠', error:'暂时不可用'}
const button=(key,icon,title)=>`<button type="button" data-partner="${key}">${i(icon,15)}${title}</button>`

// The console owns settings and consent. The pet has its own authenticated page and audio lease.
export function createCompanion(action) {
  const host=document.createElement('section')
  document.getElementById('tools').before(host)
  host.className='lb-dock'
  host.setAttribute('aria-label','留白实时语音伙伴')
  host.innerHTML=`<div class="lb-controls">
    <button type="button" data-partner="desktop" role="switch" aria-checked="false">桌面伙伴<i class="switch"></i></button>
    <select aria-label="伙伴气质" title="气质只影响表达与微动，下一次对话采用新语气">
      <option value="calm">克制搭子</option><option value="lively">活泼伙伴</option>
    </select>
    ${button('connect','wave','实时语音')}${button('interrupt','hand','打断')}
    ${button('off','close','关麦断开')}${button('simulate','phone','模拟持机超时')}
    </div><div class="lb-hint"><b></b><span></span></div>`
  const get=key=>host.querySelector(`[data-partner="${key}"]`)
  const persona=host.querySelector('select')
  const status=host.querySelector('b'), hint=host.querySelector('.lb-hint span')
  get('desktop').title='独立桌面伙伴 · 点击小脸开始实时对话'
  get('simulate').title='仅模拟事件，真实联网并开启麦克风'
  get('off').title='关闭麦克风并撤销本轮事件唤醒'
  const disclosure='本地转写，向 MAP 35B 发送对话文字和任务状态。主动要求看图或单独授权持机视觉判断时发送单帧。限免 VoxCPM 朗读时会发送回复和已配置的音色样本及原文。不可用时改用本机慧慧。'
  get('connect').title='开启后本轮事件可短时唤醒。'+disclosure
  host.onclick=e=>{
    const btn=e.target.closest('[data-partner]')
    if (btn && !btn.disabled) action(btn.dataset.partner)
  }
  persona.onchange=()=>action(persona.value)

  function update(info) {
    const {phase,enabled,enabledElsewhere,disabled,dnd,remote,busy,active,online,opening,pet}=info
    host.dataset.phase=phase
    get('desktop').setAttribute('aria-checked',String(pet))
    get('desktop').disabled=opening || !online
    persona.disabled=!online
    if (persona.value!==info.persona) persona.value=info.persona
    get('connect').hidden=busy
    get('connect').disabled=disabled || dnd || (enabledElsewhere && !remote)
    get('interrupt').hidden=!active
    get('off').hidden=!(enabled || enabledElsewhere || busy)
    get('simulate').disabled=disabled || dnd || (enabledElsewhere && !remote) || (busy && !active && !remote)
    status.textContent=opening?'正在切换桌面伙伴…':remote?'桌面伙伴 · '+labels[phase]:
      enabledElsewhere?'其他页面已启用':enabled && !busy?'待唤醒 · 未推流':labels[phase]
    if (info.voiceSource) status.textContent+=' · '+info.voiceSource
    if (Number.isInteger(info.requests)) status.textContent+=' · MAP 今日 '+info.requests+' 次'
    const message=info.backoff || info.caption
    hint.textContent=message || disclosure
    hint.title=message?message+' · '+disclosure:disclosure
  }
  return {update,close:()=>host.remove()}
}
