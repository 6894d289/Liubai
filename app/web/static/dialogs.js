import {i} from './icons.js'
import {$, btn, toggle, choose, setting, esc, sources, boardStatus, modelStatus, reviewText} from './ui.js'

let timeout
const modal = $('modal')
export function toast(message) {
  clearTimeout(timeout)
  const box = modal.open ? $('dialogStatus') : $('toast')
  box.textContent = message
  box.hidden = false
  timeout = setTimeout(()=> { box.hidden = true }, 4100)
}

export function close() {
  if ($('frameHost') && modal.contains($('viewport'))) $('frameHost').append($('viewport'))
  if (modal.open) modal.close()
  modal.replaceChildren()
}
modal.addEventListener('cancel', e => { e.preventDefault(); close() })
modal.addEventListener('keydown', e => {
  if (e.key!=='Tab') return
  const controls=[...modal.querySelectorAll('button:enabled,input:enabled,[tabindex="0"]')]
    .filter(node=>node.getClientRects().length)
  if (!controls.length) return
  const first=controls[0], last=controls.at(-1)
  if (document.activeElement===(e.shiftKey?first:last)) {
    e.preventDefault()
    const target=e.shiftKey?last:first
    target.focus()
  }
})

export function dialog(title, body, wide=false) {
  $('toast').hidden = true
  modal.className = wide ? 'wide' : ''
  modal.innerHTML = `<div class="line head"><h2 id="mt">${esc(title)}</h2>
    ${btn('close',i('close',19),'icon','关闭')}</div>${body}
    <p id="dialogStatus" role="alert" hidden></p>`
  if (!modal.open) modal.showModal()
  const first = modal.querySelector('input, [autofocus]') || modal.querySelector('button')
  first?.focus({preventScroll:true})
}

export function confirmBox(title, copy, action) {
  dialog(title,`<p class="small break">${esc(copy)}</p>
    <div class="footer">${btn('close','取消')+btn('confirm',esc(action),'btn')}</div>`)
}

export function draft(s, entry) {
  const {task, scope, step, editing} = entry
  const same = s.running && !editing
  dialog(editing?'修改下一步':'留住下一步',
    `<p class="break">${esc(scope)}　${esc(task)}</p>
    <form id="bookmark" autocomplete="off"><label class="small" for="step">回来后要做什么？</label>
    <input id="step" required maxlength="140" spellcheck="false" value="${esc(step)}" placeholder="例如，核对表 2 的单位">
    <p class="note">${s.demo?'这项进度只留在模拟回放中。':'保存后写入本机。同名、同类型任务下次接续时提示一次。'}</p>
    <div class="footer">${btn('close','取消','ghost')}<button class="btn" value="save">保存下一步</button>
    ${same?'<button class="outline" value="rest">保存并休息</button>':''}</div></form>`)
  $('step').setSelectionRange(step.length,step.length)
}

const quality = {ok:'有效',covered:'遮挡或人脸不清',dark:'光线过暗',multiple:'多人入镜',
  unknown:'不足',disconnected:'中断'}
const signals = {hand:'手部接触',moved:'位置变化',down:'低头',change:'活动变化',pause:'停顿',
  self_reported:'本人确认',stated:'明确约定',foreground:'前台类别',idle_change:'空闲变化',
  hold:'持机',refresh:'新观测'}

function visionEvidence(review, r) {
  const visible=value=>value===true?'是':value===false?'否':'不确定'
  const facts=review.scene ? `手持手机 ${visible(review.phone_in_hand)} · 可见纸质资料 ${visible(review.paper_visible)} · ${review.paper_detail}` :
    '未获得有效视觉事实。'
  return setting('本地候选 · local_rule','连续持机满 10 秒，原计划询问 ask。')+
    setting(esc(r.name),esc(review.model+' · '+r.result+r.timing))+
    setting('可见事实',esc(facts))+
    (review.scene ? setting('情境与建议',esc(review.scene+' → '+review.proposal)) : '')+
    setting('最终动作',esc(r.final || r.result))
}

export function evidence(e, s, current=false) {
  if (!e) return toast('此记录已从最近 800 条中移出。')
  const evidence = e.signals.map(k=>signals[k]).filter(Boolean)
  const context = [s.phoneLabel,s.countdown,s.dnd?'本轮勿扰':''].filter(Boolean)
  const r=reviewText(e.review)
  const usage=e.review?.usage
  const tokens=usage?.prompt_tokens==null?'':` · 输入 ${usage.prompt_tokens} / 输出 ${usage.completion_tokens} token`
  const final=r?.final?'最终'+r.final+'。':'仅供对照。'
  const model=r?.chain ? visionEvidence(e.review,r) : r ? setting(esc(r.name),esc(e.review.model+' · '+r.result+r.timing))+
    setting('规则对照',esc('本地规则采用'+r.rule+'。'+
      (r.advice?'模型建议'+r.advice+'，'+final:r.compare+'。'+(r.final?final:''))+tokens),
      r.advice?`<span class="tag">${r.compare}</span>`:'') :
    setting('模型复核','本事件未调用模型，无耗时与对照结果。')
  dialog(current?'当前决策依据':'事件详情 · '+e.time,
    (current?`<h3>${esc(s.card.title)}</h3><p class="note">${esc(s.card.detail)}</p>
      <p class="small">${esc(context.join(' · '))}</p>`:'')+
    setting((current?'最近事件　':'')+esc(e.title),esc(e.text),'<span class="tag">L'+e.level+'</span>')+
    setting('来源与时间',`${sources[e.source]} · 本轮 ${esc(e.time)}${e.duration?' · 持续 '+e.duration+' 秒':''}`)+
    setting('判断依据',`${quality[e.quality] || '未知'} · ${evidence.length?evidence.join('、'):'按事件与本轮约定处理'}
      <br>${e.basis==='minicpm'?'MiniCPM 复核':e.basis==='simulated_response'?'模拟响应':'本地规则'} · ${esc(e.reason)} · ${e.evidence.length} 条关联证据`)+
    model+'<p class="small">干预等级仅表示执行方式。放下手机、离座或失联都不代表已经回到任务。</p>')
}

export function details(action,s,ui) {
  switch(action) {
    case 'settings':
      dialog('工作台设置', `<p class="note">本机运行，当前使用${s.demo?'虚拟时钟及独立模拟进度':'真实时钟及本机日常进度'}。
        关闭所有页面会保留计时，没有系统通知。再次运行 web.cmd 可重开。</p>`+
        choose('mode','swap',s.demo?'切换到日常专注':'切换到模拟回放','切换前会再次确认。')+
        choose('devices','shield','感知与设备','分别控制相机、活动统计、后台陪伴和语音播报。')+
        choose('resources','wave','资源与运行状态','查看本机进程读数和降载情况。')+
        choose('exit','close','退出助手','结束会话、停止输入，关闭本机服务。'))
      break
    case 'endMenu':
      dialog('结束本轮', `<p class="small break">${esc(s.task)}</p>`+
        choose('finish','check','完成任务','本轮目标已经完成，查看小结。')+
        choose('stop','clock','结束本轮','撤销临时约定和设备授权，保留已存进度。')+
        choose('save','bookmark','先保存下一步','记录下次回来要做什么。'))
      break
    case 'agreement':
      dialog('调整本轮约定', `<p class="small break">${esc(s.scope)}　${esc(s.task)}</p>`+
        setting('使用手机',esc(s.phoneLabel))+
        `<div class="seg">${btn('allow','允许查一次资料 · 2 分钟','outline','',!s.running||s.dnd||!s.present)}
         ${btn('disallow','清除许可','ghost','',!s.running)}
         ${btn(s.manual?'phone_down':'phone_start',s.manual?'我已放下手机':'手动开始用手机','ghost','',
              !s.running || (!s.manual && (s.protected || !!s.prompt || !s.reliable)))}</div>`+
        setting('回访与静默',esc(s.countdown),btn('cancel','取消约定','link'))+
        setting('本轮勿扰','清除预约，仅回应主动操作。已授权的输入可单独停止。',
          toggle('dnd','勿扰',s.dnd,!s.running&&!s.dnd))+
        setting('长期偏好','单独确认“还差一点”时是否先问要不要存进度。',btn('memory','查看偏好','link'))+
        `<div class="footer">${btn('stop_inputs','停止采集','outline danger','',
          !s.devices.mode&&!s.devices.windows&&!s.voice?.recording&&!s.voice?.transcribing&&!s.voice?.speaking)}
          ${btn('close','完成','btn')}</div>`)
      break
    case 'compare':
      dialog('规则对照',`<p class="small">设计对照时共用同一段逐帧特征与采集时间戳，只使用当时已经出现的证据。</p>`+
        setting('AuraGuard · 手机可见计时规则复现','手机首次可见开始计时，有效帧未见就清零，缺帧标为未知。原阈值为 5 秒，对齐阈值为 10 秒。只比较警告是否亮起。')+
        setting('A · 留白本地规则','结合手部、位置、持续时间和已登记许可。连续持机满 10 秒且没有保护条件时产生询问候选。仅见手机不足以判断用途。')+
        setting('B · MiniCPM 文字复核',modelStatus(s)+'。单次授权后只复核没有登记许可的持续持机事件，建议等待或询问。')+
        setting('C · 持机视觉判断（35B 单帧）',(s.model?.visionEnabled?'本轮已开启。':'默认关闭。')+
          '单独授权后，由 35B 判断一张画面。见到纸质资料或证据不足时保持安静。仅屏幕预告 6 秒后收回，语音询问需另开实时语音伙伴并在预告结束时复查持机状态。')+
        '<p class="note">在决策记录中可以核对本地规则、模型建议和最终行动。已有许可、证据不足或模型超时时的静默不计为模型主动等待。</p>')
      break
    case 'help':
      dialog('指令帮助', '<p class="small">点击下方短句填入对话框，发送后执行。日常任务也可点击「开始说话」再点「停止说话」，最多录 8 秒。音频不保存、不上传，本机转写后尝试执行。</p>'+
        ['还差一点','五分钟后再问','取消回访','我在思考','我在查资料','本次别打扰','关闭勿扰',
         '保存进度，下一步核对表 2 的单位','以后写报告时先问我要不要存进度','我回来了'].map((t,j)=>
           btn('fill:'+j,esc(t),'choice')).join(''))
      break
    case 'mirrorInfo':
      dialog('松果 CAM 模拟镜像','<p class="sdesc">板卡'+boardStatus(s)+'。拖动十字区域或用方向键移动视线，按 Home 回中。亮度只改变本页模拟小屏，不会改变电脑屏幕。</p>')
      break
    case 'chartInfo':
      dialog('近 60 秒时间轴',setting('持机与手动计时','深色实线高位表示观察到手持候选，棕色为本人计时。灰色虚线表示未知，低位表示当时未观察到持机或已放下。')+
        setting('许可与保护','蓝色高位表示使用手机许可、预约等待、静默或勿扰生效。虚线表示本轮尚未覆盖的时间。')+
        setting('刷新','最多每秒更新一次。页面隐藏或降载时暂停。',toggle('charts','时间轴',!!s.devices.charts)))
      break
    case 'expand':
      if (!$('viewport') || $('canvas').hidden) return
      dialog('第一视角 · '+s.devices.label,'<div id="large"></div><div class="footer">'+
        btn('preview','隐藏预览')+btn('stop_inputs','停止采集','outline danger')+'</div>',true)
      $('large').append($('viewport'))
      $('expand').hidden=true
      break
  }
}
