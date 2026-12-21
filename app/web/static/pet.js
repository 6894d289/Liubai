import {partnerUI} from './partner.js'
import {createFace} from './pet-face.js'

const tab=crypto.randomUUID(), native=window.chrome?.webview
const ticket=location.hash.slice(1)
if (ticket) history.replaceState(null,'',location.pathname)
let csrf, state, stream, heartbeat, order=0, connected=false, closed=false
const partner=partnerUI(tab,()=>csrf,send,action=>createFace(action,(phase,x,y)=>{
  native?.postMessage({liubai:'drag',phase,x,y})
}))

async function post(path,body,key=csrf,keepalive=false) {
  const r=await fetch(path,{method:'POST',cache:'no-store',keepalive,
    headers:{'X-Liubai':key,'Content-Type':'application/json'},body:JSON.stringify(body)})
  const result=await r.json().catch(()=>({}))
  if (!r.ok) throw new Error(result.error || '工作台未连接。')
  return result
}

function receive(next) {
  if (closed || state && next.seq<=state.seq) return
  if (next.closed) return close()
  state=next
  if (connected) partner.update(state,true)
}

async function refresh() {
  const r=await fetch('pet-state',{cache:'no-store'})
  if (!r.ok) throw new Error('入口已过期。')
  csrf=r.headers.get('X-Liubai')
  receive(await r.json())
}

async function send(op,args={}) {
  if (!connected) throw new Error('请从工作台重开桌面伙伴。')
  const result=await post('command',{op,args,tab,epoch:state.epoch,version:state.version,id:crypto.randomUUID()})
  if (result.seq>state.seq) await refresh()
  return result
}

function view(visible) {
  return post('command',{op:'view',order:++order,tab,visible,screen:'pet',chart:false,preview:''},csrf,!visible)
}

function close() {
  if (closed) return
  closed=true
  partner.close()
  clearInterval(heartbeat)
  if (connected) view(false).catch(()=>{})
  connected=false
  stream?.close()
  window.close()
}

async function start() {
  if (ticket) await post('enter',{ticket},ticket)
  await refresh()
  stream=new EventSource('stream?tab='+tab+'&pet=1')
  stream.onmessage=e=>receive(JSON.parse(e.data))
  stream.addEventListener('closing',close)
  stream.onerror=close
  stream.onopen=async()=>{
    try {
      await view(!document.hidden)
      await refresh()
      if (closed) return
      document.getElementById('pet').hidden=false
      connected=true
      partner.update(state,true)
      native?.postMessage({liubai:'ready'})
      heartbeat=setInterval(()=>{ if (!document.hidden) view(true).catch(close) },2000)
    } catch { close() }
  }
}

document.addEventListener('visibilitychange',()=>{
  if (!connected) return
  if (document.hidden) partner.stop()
  view(!document.hidden).catch(close)
})
window.addEventListener('pagehide',close)
start().catch(close)
