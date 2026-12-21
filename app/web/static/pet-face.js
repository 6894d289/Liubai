import {i} from './icons.js'

const mic = '<svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4m-3 0h6"/></svg>'
const commands = {
  connect:['开始对话',mic],
  interrupt:['打断并继续倾听',i('hand',16)],
  off:['关麦断开',i('close',16)]
}

export function createFace(action, drag) {
  const byId=id=>document.getElementById(id)
  const pet=byId('pet'), face=byId('face'), voice=byId('voice'), dnd=byId('dnd')
  const bubble=byId('bubble'), words=bubble.querySelector('span')
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  let blink, glance, reset, fade, pointer, moved=false

  function still() {
    clearTimeout(blink)
    clearTimeout(glance)
    clearTimeout(reset)
    byId('eyes').getAnimations().forEach(a=>a.cancel())
    pet.style.removeProperty('--look')
  }

  // Repeated server snapshots must not restart the same blink or glance.
  function motion() {
    still()
    if (pet.dataset.phase!=='quiet' || reduced.matches) return
    const lively=pet.dataset.persona==='lively'
    function nextBlink() {
      blink=setTimeout(()=>{
        byId('eyes').animate({transform:['scaleY(1)','scaleY(.08)','scaleY(1)']},
          {duration:170,easing:'ease-in-out'})
        nextBlink()
      },3000+Math.random()*(lively?3000:4000))
    }
    function nextGlance() {
      glance=setTimeout(()=>{
        const dx=(Math.random()*2-1)*(lively?7:3)
        const dy=(Math.random()*2-1)*(lively?3:1.5)
        const tilt=lively && Math.random()<.35?dx*.55:0
        pet.style.setProperty('--look','translate('+dx+'px,'+dy+'px) rotate('+tilt+'deg)')
        reset=setTimeout(()=>pet.style.removeProperty('--look'),1050+Math.random()*1100)
        nextGlance()
      },(lively?4800:9500)+Math.random()*7200)
    }
    nextBlink()
    nextGlance()
  }

  function level(value) {
    pet.style.setProperty('--level',String(Math.max(0, Math.min(1, value || 0))))
  }

  function update({phase, persona='calm', caption, notice, dnd:quiet, enabled, active, disabled, enabledElsewhere}) {
    const changed=phase!==pet.dataset.phase
    if (changed || persona!==pet.dataset.persona) {
      Object.assign(pet.dataset,{phase,persona})
      if (changed) level(0)
      motion()
    }
    const canInterrupt=phase==='speaking' || active && phase==='thinking'
    const command=canInterrupt?'interrupt':active || phase==='thinking'?'off':'connect'
    // After a conversation the face starts a new turn. The toolbar can still revoke wakeups.
    const button=command==='connect' && enabled?'off':command
    const blocked=disabled || enabledElsewhere || quiet || phase==='protected' || phase==='sleep'
    face.setAttribute('aria-disabled',String(command==='connect' && !!blocked))
    face.setAttribute('aria-label',commands[command][0])
    face.dataset.action=command
    voice.disabled=button==='connect' && !!blocked
    if (voice.dataset.action!==button) {
      voice.dataset.action=button
      voice.title=commands[button][0]
      voice.setAttribute('aria-label',voice.title)
      voice.innerHTML=commands[button][1]
    }
    dnd.setAttribute('aria-pressed',String(!!quiet))
    dnd.title=quiet?'解除勿扰':'勿扰'
    dnd.setAttribute('aria-label',dnd.title)
    const text=notice || (['preview','speaking','error'].includes(phase)?String(caption||'').trim():'')
    const chars=Array.from(text)
    const brief=phase==='error' && chars.length>24?chars.slice(0,23).join('')+'…':chars.slice(-24).join('')
    if (changed || brief!==words.textContent) {
      clearTimeout(fade)
      words.textContent=brief
      bubble.classList.toggle('show',!!brief)
      if (phase==='error') fade=setTimeout(()=>bubble.classList.remove('show'),4200)
    }
  }

  face.onpointerdown=e=>{
    if (e.button!==0 || !e.isPrimary) return
    pointer=e
    moved=false
    face.setPointerCapture(e.pointerId)
  }
  face.onpointermove=e=>{
    if (e.pointerId!==pointer?.pointerId) return
    if (!moved) {
      if (Math.hypot(e.screenX-pointer.screenX,e.screenY-pointer.screenY)<4) return
      moved=true
      pet.classList.add('dragging')
      drag('start',pointer.screenX,pointer.screenY)
    }
    drag('move',e.screenX,e.screenY)
  }
  face.onpointerup=face.onpointercancel=face.onlostpointercapture=e=>{
    if (e.pointerId!==pointer?.pointerId) return
    pointer=null
    pet.classList.remove('dragging')
    if (moved) drag('end',e.screenX,e.screenY)
  }
  face.onclick=e=>{
    if ((!moved || !e.detail) && face.getAttribute('aria-disabled')!=='true') action(face.dataset.action)
  }
  face.oncontextmenu=e=>{
    e.preventDefault()
    if (voice.dataset.action && voice.dataset.action!=='connect') action('off')
  }
  voice.onclick=()=>action(voice.dataset.action)
  dnd.onclick=()=>action('dnd')
  byId('console').innerHTML=i('monitor',16)
  byId('console').onclick=()=>action('console')
  reduced.addEventListener('change',motion)
  motion()
  return {update,level,close(){
    still()
    clearTimeout(fade)
    reduced.removeEventListener('change',motion)
  }}
}
