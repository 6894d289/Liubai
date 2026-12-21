import {createAudio} from './audio.js'

// One live audio turn belongs to one tab. A sleeping partner holds no stream or mic.
export function partnerUI(tab, csrf, send, mount) {
  let state, current, error='', online=false, suspended='', lastCall=''
  const panel=mount(action)
  let opening=false, popup

  async function desktop(action) {
    const r=await fetch('desktop',{method:'POST',cache:'no-store',
      headers:{'X-Liubai':csrf(),'Content-Type':'application/json'},
      body:JSON.stringify({action,tab})})
    if (!r.ok) throw new Error('桌面伙伴暂时不可用。')
    return r.json()
  }

  async function togglePet() {
    if (opening) return
    opening=true
    error=''
    paint()
    try {
      if (state.partner.pet) {
        await desktop('close')
      } else {
        // A slow native startup can exhaust the browser's popup activation.
        // Keep the fresh fallback invitation for a direct click in that case.
        if (!popup) popup=(await desktop('open')).popup
        if (popup) {
          const width=220, height=216
          const left=(screen.availLeft||0)+screen.availWidth-width-24
          const top=(screen.availTop||0)+screen.availHeight-height-48
          const win=window.open(popup,'_blank',`popup,width=${width},height=${height},left=${left},top=${top}`)
          if (!win) throw new Error('请允许弹窗，再点一次桌面伙伴。')
          popup=null
        }
      }
    } finally {
      opening=false
      paint()
    }
  }

  function paint() {
    if (!state) return
    const {partner:p,dnd,open,running,protected:quiet}=state
    const enabled=p.owner===tab
    const blocked=dnd || p.phase==='sleep' || p.phase==='protected'
    // Surface throttling on the idle face without replacing a preview or live speech.
    const waiting=!current && !p.id && !p.quietBackoff && p.phase!=='preview' && p.backoff
    const preview=p.phase==='preview' && current?.phase==='listening'
    const phase=blocked || preview?p.phase:error || waiting?'error':current?.phase || p.phase
    const notice=!blocked && !error && !waiting && p.bubble
    const caption=blocked?'':waiting || error || notice || current?.caption || p.message
    panel.update({enabled,active:!!current?.ready,enabledElsewhere:!!p.owner&&!enabled,
      disabled:!online || !!p.backoff || state.demo || state.devices.mode==='sample' || !!(open && (!running || quiet)),
      dnd,caption,notice,phase,persona:p.persona,pet:!!p.pet,opening,online,requests:p.requests,backoff:p.backoff,voiceSource:p.voiceSource,
      remote:!!p.pet && p.pet===p.owner && !enabled, busy:!!current || !!p.id})
  }

  function end(notify=true) {
    const c=current
    if (!c) return
    current=null
    c.early.length=0
    c.abort.abort()
    c.audio.close()
    if (notify && c.id) post(c,'close').catch(()=>{})
  }

  function post(c,cmd,data=null) {
    return fetch('duplex',{method:'POST',cache:'no-store',signal:cmd==='close'?undefined:c.abort.signal,
      headers:{'X-Liubai':csrf(),'X-Tab':tab,'X-Call':c.id,'X-Audio':cmd,'Content-Type':'application/octet-stream'},
      body:data}).then(r=>{
        if (!r.ok) throw new Error('实时会话已结束。')
        return r
      })
  }

  function fail(c,message) {
    if (c!==current) return
    error=message
    const started=!!c.id || state?.partner?.owner===tab
    end()
    paint()
    if (started) send('partner_off').catch(()=>{})
  }

  function transmit(c,cmd,body) {
    if (current===c && c.id) post(c,cmd,body).catch(()=>fail(c,'实时连接中断，请重新开启。'))
  }

  function skipTail(c,voiced) {
    // Ignore a clipped utterance until three quiet 200 ms chunks cover an ASR pause.
    c.skip=voiced?3:Math.max(0,c.skip-1)
  }

  function deliver(c,{data,voiced}) {
    if (c.skip) {
      data.fill(0)
      skipTail(c,voiced)
    }
    // An early frame and the first live one can arrive together. Keep PCM ordered.
    c.sent=c.sent.then(()=>current===c && post(c,'frame',data))
      .catch(()=>fail(c,'实时连接中断，请重新开启。'))
  }

  function capture(c,data) {
    if (current!==c) return
    const frame={data:new Uint8Array(data),voiced:c.voiced}
    c.voiced=false
    if (c.ready) return deliver(c,frame)
    // Manual connection only. Hold at most two complete seconds locally.
    if (c.early.length===10) skipTail(c,c.early.shift().voiced)
    c.early.push(frame)
  }

  function interrupt(c) {
    if (current!==c || !c.ready || c.mute) return
    c.mute=true
    c.reply=false
    c.audio.interrupt()
    c.phase='listening'
    c.caption='我在听，请继续。'
    transmit(c,'interrupt')
    paint()
  }

  function prepare() {
    end()
    error=''
    const c=current={id:'',ready:false,phase:'thinking',caption:'正在准备麦克风…',
      abort:new AbortController(),voice:-Infinity,mute:false,reply:false,
      early:[],sent:Promise.resolve(),voiced:false,skip:0}
    c.audio=createAudio({
      onChunk:data=>capture(c,data),
      onLevel:panel.level,
      onSpeaking:yes=>{
        if (c!==current) return
        c.phase=yes?'speaking':c.reply?'thinking':'listening'
        if (!yes && !c.mute) transmit(c,'drained')
        if (yes && !c.played) {
          c.played=true
          transmit(c,'played')
        }
        paint()
      },
      onVoice:()=>{
        c.voiced=true
        if (current!==c || !c.ready) return
        if (c.reply || c.audio.pending()) interrupt(c)
        if (performance.now()-c.voice<900) return
        c.voice=performance.now()
        transmit(c,'voice')
      },
      onError:message=>fail(c,message)
    })
    c.open=c.audio.open().then(()=>true,e=>{ fail(c,e.message); return false })
    paint()
    return c
  }

  function event(c,msg) {
    if (current!==c) return
    if (msg.type==='error') return fail(c,msg.value || '语音服务暂时不可用。')
    if (msg.type==='resumed') {
      if (!c.mute) c.audio.interrupt() // The controller withdrew an in-flight reminder.
      c.mute=false
    }
    if (c.mute) return // Ignore replies already in transit when the user interrupted.
    if (msg.type==='created') {
      c.phase='thinking'
      c.caption='已连接 MiniCPM-V，正在准备对话…'
    } else if (msg.type==='ready') {
      c.audio.start()
      c.ready=true
      c.phase='listening'
      c.caption=state.partner.reason?'正在核对这次约定…':
        c.skip?'刚才连接较慢，请再说一遍。':'我在听，可以说话了。'
      for (const frame of c.early) deliver(c,frame)
      c.early.length=0
    } else if (msg.type==='listen' || msg.type==='resumed') {
      c.reply=false
      // TTS can finish sending while the last part is still playing.
      if (c.ready && !c.audio.pending()) c.phase='listening'
    } else if (['thinking','text','audio'].includes(msg.type)) {
      if (!c.reply) {
        c.reply=true
        c.played=false
        c.caption=''
      }
      if (c.phase!=='speaking') c.phase='thinking'
      if (msg.type==='text') c.caption=(c.caption+msg.value).slice(-160)
      if (msg.type==='audio') {
        const raw=atob(msg.value)
        const bytes=new Uint8Array(raw.length)
        for (let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i)
        c.audio.play(bytes.buffer)
      }
    }
    paint()
  }

  async function run(c,id) {
    c.id=id
    if (!await c.open || c!==current) return
    c.caption='正在核实 MAP 权限与限免状态…'
    if (!state.partner.reason) {
      // The local controller has granted this manual call. Never prebuffer event wakes.
      c.audio.start()
      c.caption='正在连接，开头两秒会暂存在本机。'
    }
    paint()
    const response=await post(c,'open')
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader()
    let tail=''
    while (current===c) {
      const {value,done}=await reader.read()
      if (current!==c) return
      if (done) { end(false); paint(); return }
      const lines=(tail+value).split('\n')
      tail=lines.pop()
      for (const line of lines) if (line) event(c,JSON.parse(line))
    }
  }

  async function action(name) {
    if (name==='interrupt') return current && interrupt(current)
    try {
      if (name==='desktop') return await togglePet()
      if (name==='console') return await desktop('console')
      if (name==='calm' || name==='lively') return await send('persona',{persona:name})
      if (name==='off' || name==='dnd') {
        stop()
        error=''
        if (name==='dnd' && !state.open) await send('start',{task:'桌面陪伴',scope:'其他',allow:false})
        await send(name==='off'?'partner_off':state.dnd?'dnd_off':'dnd_on')
      } else {
        const pet=state.partner.pet
        if (pet && pet!==tab && (!state.partner.owner || state.partner.owner===pet)) {
          error=''
          return await send(name==='simulate'?'partner_simulate':'partner_start',
            {enabled:true,access:state.accessVersion,pet})
        }
        // Start browser permission and AudioContext from this click, not from an SSE callback.
        const c=prepare()
        if (!await c.open || c!==current) return
        c.caption='正在连接…'
        paint()
        await send(name==='simulate'?'partner_simulate':'partner_start',
          {enabled:true,access:state.accessVersion})
      }
    } catch(e) {
      if (name==='connect' || name==='simulate') end()
      error=e.message
      paint()
    }
  }

  function stop() {
    suspended=state?.partner?.id
    end()
    paint()
  }

  function update(s,connected) {
    if (!s?.partner) return
    if (s.epoch!==state?.epoch || s.partner.pet!==state?.partner.pet || s.partner.id && s.partner.id!==state?.partner.id) error=''
    state=s
    online=connected
    const p=s.partner
    // Pausing a task by voice keeps the same call. Only the assistant's
    // protection state or loss of its lease ends that conversation.
    const blocked=!online || s.demo || s.dnd || p.phase==='protected' || p.phase==='sleep'
    if (blocked) end()
    const id=!blocked && p.owner===tab?p.id:''
    if (current?.id && id!==current.id) end()
    if (id && id!==suspended && id!==lastCall) {
      lastCall=id
      const c=current || prepare()
      run(c,id).catch(()=>fail(c,'实时连接中断，请重新开启。'))
    }
    paint()
  }
  return {update,stop,close(){ stop(); panel.close() }}
}
