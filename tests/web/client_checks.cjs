// No browser, devices, sockets or real timers. Exercise the shipped modules unchanged.
const assert = require('node:assert/strict')
const vm = require('node:vm')
const {readFileSync} = require('node:fs')
const path = require('node:path')
const flush = () => new Promise(resolve=>setImmediate(resolve))

const events = {}, nodes = {}, posts = []
const document = {
  hidden:false, getElementById:id=>nodes[id] || null,
  addEventListener:(name,fn)=>{ events[name]=fn }
}
for (const id of ('screen tools nav notice bottom resource diagnostics connection toast dialogStatus modal step '+
    'cameraTools shade canvas hud stamp expand mirrorStatus recent capabilities permissions reviewAgreement').split(' ')) {
  nodes[id] = {id, dataset:{}, open:false, classList:{toggle(){}}, setAttribute(){}, setSelectionRange(){},
    contains:()=>false, querySelector:()=>null, replaceChildren(){this.innerHTML=''}, addEventListener(){},
    showModal(){this.open=true}, close(){this.open=false}}
}
const state = {
  status:'active',open:true,running:true,task:'示例任务',scope:'报告',epoch:'initial',seq:1,version:4,
  bookVersion:1,accessVersion:1,recent:[],card:{kind:'quiet'},resources:{requested:'idle',level:0},
  summary:{model_calls:0},boardConnected:false,model:{configured:false},
  devices:{feed:'',mode:'',label:'虚拟相机',calibrated:[false,false,false]}
}
let stream, n=0, respond
function change(fields={}) {
  state.seq++
  state.version++
  Object.assign(state,fields)
}
function push(fields) {
  change(fields)
  stream.onmessage({data:JSON.stringify(state)})
}
function response(body,status=200) {
  const copy=structuredClone(body)
  return {ok:status===200,status,headers:{get:()=> 'fake-csrf'},json:async()=>copy}
}
async function fetch(url, options) {
  if (url==='state') return response(state)
  if (url==='book') return response({loaded:true,epoch:state.epoch,version:state.bookVersion,notes:[]})
  assert.equal(url,'command')
  const cmd=JSON.parse(options.body)
  posts.push(cmd)
  if (cmd.op==='view') return response({seq:state.seq})
  if (respond) return respond(cmd)
  change()
  return response({seq:state.seq,epoch:state.epoch})
}
const context=vm.createContext({
  document,window:{addEventListener(){},scrollTo(){}},location:{hash:''},
  EventSource:class {constructor(){stream=this} addEventListener(){} close(){}},
  crypto:{randomUUID:()=>String(++n)},fetch,setTimeout(){},setInterval(){},clearInterval(){},clearTimeout(){}
})
const modules = new Map()
function load(name) {
  name=path.basename(name)
  if (!modules.has(name)) {
    const source=readFileSync(path.join('app/web/static',name),'utf8')
    modules.set(name,new vm.SourceTextModule(source,{context,identifier:name,
      initializeImportMeta(meta){meta.url='file:///'+name}}))
  }
  return modules.get(name)
}
async function click(a) {
  const button={dataset:{a},isConnected:true}
  events.click({target:{closest:()=>button},detail:1})
  await flush()
}
async function save(step) {
  nodes.step.value=step
  await events.submit({preventDefault(){},target:{id:'bookmark',isConnected:true},submitter:{value:'save'}})
}
function hide(hidden) {
  document.hidden=hidden
  events.visibilitychange()
}
const commands = op=>posts.filter(p=>p.op===op)

async function run() {
  const main=load('main.js')
  await main.link(load)
  await main.evaluate()
  await flush()
  await stream.onopen()
  assert.equal(nodes.screen.dataset.connected,'true')
  assert.match(nodes.resource.innerHTML,/API 0/)
  assert.match(nodes.mirrorStatus.textContent,/未连接/)

  // An unrelated change while typing uses the latest version. A racing 409 may retry once.
  await click('save')
  assert.match(nodes.modal.innerHTML,/留住下一步/)
  push()
  const base=state.version
  respond=cmd=>{
    change()
    return commands('save').length===1 ? response({error:'版本冲突'},409) : response({seq:state.seq})
  }
  await save('保留原草稿')
  const writes=commands('save')
  assert.equal(writes.length,2)
  assert.equal(writes[0].version,base)
  assert.equal(writes[1].version,base+1)
  assert.equal(writes[0].id,writes[1].id)
  assert.equal(writes[1].args.step,'保留原草稿')
  assert.equal(nodes.modal.open,false)

  // A competing edit is material. Keep the text and avoid overwriting it on the server.
  await click('save')
  respond=()=>{change({bookVersion:2});return response({},409)}
  await save('有冲突的草稿')
  assert.equal(commands('save').length,3)
  assert.equal(nodes.modal.open,true)
  assert.equal(nodes.step.value,'有冲突的草稿')
  assert.equal(nodes.step.readOnly,false)
  assert.match(nodes.dialogStatus.textContent,/避免覆盖/)
  await click('close')

  await click('save')
  respond=()=>{change();return response({},409)}
  await save('连续冲突')
  assert.equal(commands('save').length,5)
  assert.equal(nodes.modal.open,true)
  assert.equal(nodes.step.value,'连续冲突')
  push({epoch:'replacement'})
  assert.equal(nodes.modal.open,false)

  // A page never opts into someone else's feed. Consent becomes stale on hide or revocation.
  push({devices:{...state.devices,mode:'camera',feed:'another-page'}})
  assert.equal(commands('view').some(p=>p.preview),false)
  push({devices:{...state.devices,mode:'',feed:''}})
  await click('camera_on')
  hide(true)
  hide(false)
  await click('confirm')
  assert.equal(commands('camera_on').length,0)
  await click('close')
  await click('camera_on')
  push({accessVersion:2})
  await click('confirm')
  assert.equal(commands('camera_on').length,0)
  await click('close')

  await click('camera_on')
  assert.match(nodes.modal.innerHTML,/开启并预览/)
  push()
  const before=state.version
  respond=()=>{
    change({devices:{...state.devices,mode:'camera',feed:'confirmed-feed'}})
    return response({seq:state.seq,epoch:state.epoch,openedFeed:state.devices.feed})
  }
  await click('confirm')
  const grants=commands('camera_on')
  assert.equal(grants.length,1)
  assert.equal(grants[0].version,before)
  assert.equal(grants[0].args.confirmed,true)
  assert.equal(commands('view').at(-1).preview,'confirmed-feed')
  assert.equal(commands('view').at(-1).tab,grants[0].tab)
  hide(true)
  assert.equal(commands('view').at(-1).preview,'')
  hide(false)
  assert.equal(commands('view').at(-1).preview,'')

  // Camera success received while hidden cannot subscribe later.
  push({devices:{...state.devices,mode:'',feed:''}})
  await click('camera_on')
  respond=()=>{
    hide(true)
    change({devices:{...state.devices,mode:'camera',feed:'hidden-feed'}})
    return response({seq:state.seq,openedFeed:'hidden-feed'})
  }
  await click('confirm')
  hide(false)
  assert.equal(commands('view').some(p=>p.preview==='hidden-feed'),false)

  const review={model:'MiniCPM-V-4.7-1B',simulated:true,status:'valid',latencyMs:12.5,
    rule:'ask',proposal:'wait',comparison:'different'}
  push({recent:[{id:'event1',source:'replay',signals:[],evidence:['event1'],review}],
    boardConnected:true,summary:{model_calls:3},model:{configured:true,simulated:true,connected:true,authorized:true}})
  assert.match(nodes.mirrorStatus.textContent,/已连接/)
  assert.match(nodes.resource.innerHTML,/API 3/)
  assert.match(nodes.recent.innerHTML,/离线替身.*1B.*12.5 ms.*不同/)
  await click('entry:event1')
  assert.match(nodes.modal.innerHTML,/本地规则采用询问。模型建议等待/)
  await click('close')
  await click('devices')
  assert.match(nodes.capabilities.innerHTML,/离线替身.*已就绪/)
  push({model:{configured:true,phoneEnabled:true,connected:true}, reliable:true})
  assert.match(nodes.capabilities.innerHTML,/单次文字复核/)
  await click('model_once')
  assert.match(nodes.modal.innerHTML,/报告任务/)
  assert.doesNotMatch(nodes.modal.innerHTML,/示例任务/)
  nodes.reviewAgreement.value='这次查单位，给我两分钟'
  hide(true)
  hide(false)
  await click('confirm')
  assert.equal(commands('model_once').length,0)
  await click('close')
  respond=null
  await click('model_once')
  await click('confirm')
  assert.equal(commands('model_once').length,1)
  const grant=commands('model_once')[0].args
  assert.equal(grant.agreement,nodes.reviewAgreement.value)
  assert.equal(grant.scope,'报告')
  assert.equal(grant.confirmed,true)
  assert.equal(grant.task,undefined)
  push({model:{configured:true,phoneEnabled:true,phoneArmed:true,authorized:true}})
  assert.match(nodes.capabilities.innerHTML,/撤销复核/)
  assert.match(nodes.permissions.innerHTML,/请先撤销单次文字复核.*data-a="phone_vision"\s+disabled/s)
  await click('model_off')
  assert.equal(commands('model_off').length,1)
  push({recent:[{id:'result',source:'clock',basis:'minicpm',signals:[],evidence:['event1'],
    review:{...review,simulated:false,final:'wait',usage:{prompt_tokens:220,completion_tokens:35}}}]})
  await click('entry:result')
  assert.match(nodes.modal.innerHTML,/模型建议等待，最终等待。.*输入 220 .*输出 35 token/)
  await click('close')
  push({model:{configured:false},boardConnected:false})
  assert.match(nodes.capabilities.innerHTML,/未接入.*未连接/s)

  // Single-frame review requires explicit consent for the current camera feed.
  assert.match(nodes.permissions.innerHTML,/持机视觉判断（35B 单帧）.*aria-checked="false" data-a="phone_vision"/s)
  await click('phone_vision')
  assert.match(nodes.modal.innerHTML,/持机满 10 秒.*MAP 35B.*1 帧.*不落盘.*不开麦/s)
  push({devices:{...state.devices,feed:'replacement-feed'}})
  await click('confirm')
  assert.equal(commands('phone_vision').length,0)
  await click('close')
  await click('phone_vision')
  await click('confirm')
  assert.deepEqual(commands('phone_vision')[0].args,{enabled:true,access:state.accessVersion,feed:'replacement-feed'})
  push({model:{configured:true,phoneEnabled:true,visionEnabled:true,visionPending:true}})
  assert.match(nodes.tools.innerHTML,/35B 判断中/)
  assert.match(nodes.capabilities.innerHTML,/data-a="model_once"\s+disabled/)
  let release
  respond=cmd=>cmd.op==='phone_vision' ? response({seq:state.seq}) : new Promise(resolve=>{release=resolve})
  await click('cal_reset')
  await click('phone_vision')
  assert.equal(commands('phone_vision')[1].args.enabled,false)
  assert.equal(nodes.modal.open,false)
  release(response({seq:state.seq}))
  await flush()
  respond=null

  const visual={phase:'vision',model:'MiniCPM-V-4.7-35B-A3B',rule:'ask',status:'valid',
    scene:'paper_lookup',phone_in_hand:true,paper_visible:true,paper_detail:'左侧<笔记>',
    proposal:'voice_ask',final:'wait',changed:true,latencyMs:702}
  const candidate={id:'grip',time:'00:10',source:'camera',signals:['hand'],evidence:['grip'],review:visual}
  push({model:{configured:false},recent:[candidate]})
  assert.match(nodes.recent.innerHTML,/本地候选 ask.*35B.*左侧&lt;笔记&gt;.*改判为静默 wait.*702 ms/)
  await click('why')
  assert.match(nodes.modal.innerHTML,/local_rule.*可见纸质资料 是.*paper_lookup → voice_ask.*静默 wait/s)
  assert.doesNotMatch(nodes.modal.innerHTML,/<笔记>|纸面提取/)
  await click('close')
  push({recent:[{...candidate,review:{...visual,status:'timeout',scene:null,proposal:null}}]})
  assert.match(nodes.recent.innerHTML,/超时.*静默 wait/)
  assert.doesNotMatch(nodes.recent.innerHTML,/改判为/)

  // Only the current page can fetch its transcript, even with shared state updates.
  const voice={enabled:false,recording:false,transcribing:false,speaking:false,error:'',owner:'',hasResult:false}
  const tab=commands('view').at(-1).tab
  push({voice})
  assert.match(nodes.capabilities.innerHTML,/试听一句.*aria-checked="false" data-a="voice_on"/s)
  await click('voice_on')
  assert.equal(commands('voice_on').length,0)
  push({accessVersion:state.accessVersion+1})
  await click('confirm')
  assert.equal(commands('voice_on').length,0)
  await click('close')
  await click('voice_on')
  await click('confirm')
  assert.equal(commands('voice_on')[0].args.confirmed,true)
  assert.equal(commands('voice_on')[0].args.access,state.accessVersion)
  push({voice:{...voice,enabled:true}})
  assert.match(nodes.tools.innerHTML,/语音已开启/)
  await click('voice_test')
  await click('voice_off')
  assert.equal(commands('voice_test').length,1)
  assert.equal(commands('voice_off').length,1)
  await click('overview')
  for (const id of ['say','taskName','pushToTalk','voiceResult','level'])
    nodes[id]={value:'',contains:()=>false,focus(){}}
  push({voice:{...voice,hasResult:true},level:3})
  assert.equal(commands('listen_result').length,0)
  assert.match(nodes.level.innerHTML,/L3.*语音/)
  assert.match(nodes.pushToTalk.innerHTML,/开始说话/)
  let recognized={text:'没有 <匹配>',ok:false,message:'请纠正'}
  respond=cmd=>{
    if (cmd.op==='listen_result') {
      assert.equal(cmd.token,'private')
      assert.equal(cmd.tab,tab)
      return response(recognized)
    }
    if (cmd.op==='listen_stop') change({voice:{...voice,owner:tab,transcribing:true}})
    else change({voice:{...voice,owner:tab,recording:true,starting:true}})
    return response({seq:state.seq,token:'private'})
  }
  await click('listen_start')
  assert.match(nodes.pushToTalk.innerHTML,/正在准备/)
  push({voice:{...voice,owner:tab,recording:true}})
  assert.match(nodes.pushToTalk.innerHTML,/请说话/)
  assert.match(nodes.pushToTalk.innerHTML,/停止说话/)
  await click('listen_stop')
  assert.match(nodes.pushToTalk.innerHTML,/本机转写/)
  push({voice:{...voice,hasResult:true}})
  await flush()
  assert.equal(nodes.say.value,recognized.text)
  assert.match(nodes.voiceResult.innerHTML,/没有 &lt;匹配&gt;.*请纠正/)
  push()
  assert.equal(commands('listen_result').length,1)
  assert.equal(commands('say').length,0)
  await click('devices')
  nodes.say.value=''
  await click('overview')
  assert.equal(nodes.say.value,recognized.text)

  // A result can reach SSE before the listen_start reply. Keep an existing draft.
  respond=cmd=>{
    if (cmd.op==='listen_result') return response(recognized)
    push({voice:{...voice,hasResult:true}})
    return response({seq:state.seq,token:'early'})
  }
  recognized={text:'仍需更正',ok:false}
  await click('listen_start')
  assert.equal(nodes.say.value,recognized.text)
  nodes.say.value='手写草稿'
  events.input({target:{id:'say',value:nodes.say.value}})
  recognized={text:'手写草稿不能被覆盖',ok:false}
  await click('listen_start')
  assert.equal(nodes.say.value,'手写草稿')
  assert.match(nodes.voiceResult.innerHTML,/手写草稿不能被覆盖.*填入原文/s)
  recognized={text:'我 在 思考',ok:true,message:'已执行'}
  await click('listen_start')
  assert.match(nodes.voiceResult.innerHTML,/我 在 思考.*已执行/)
  assert.equal(nodes.say.value,'手写草稿')
  recognized={text:'',ok:false,message:'麦克风不可用'}
  await click('listen_start')
  assert.match(nodes.voiceResult.innerHTML,/麦克风不可用/)
  let deliver
  respond=cmd=>{
    if (cmd.op==='listen_result') return new Promise(resolve=>{deliver=resolve})
    push({voice:{...voice,hasResult:true}})
    return response({seq:state.seq,token:'late'})
  }
  await click('listen_start')
  push({epoch:'fresh',voice})
  deliver(response({text:'过期转写',ok:false}))
  await flush()
  assert.equal(nodes.voiceResult.innerHTML,'')
  assert.equal(nodes.say.value,'')
  push({epoch:'demo',demo:true,replay:{index:0,count:1}})
  assert.equal(nodes.pushToTalk.innerHTML,'')
  const starts=commands('listen_start').length
  await click('listen_start')
  assert.equal(commands('listen_start').length,starts)
  checkBargeIn()
  await checkFace()
  checkUsage()
  await checkDuplex()
}
function checkBargeIn() {
  let processor, voices=0
  const chunks=[]
  vm.runInNewContext(readFileSync('app/web/static/audio-worklet.js','utf8'),{
    sampleRate:16000,
    AudioWorkletProcessor:class {port={postMessage(v){if(v==='voice') voices++; else chunks.push(v.byteLength)}}},
    registerProcessor(name,Processor){processor=new Processor()}
  })
  processor.port.onmessage({data:true})
  const feed=(frames,level)=>processor.process([[new Float32Array(frames*320).fill(level)]])
  feed(4,.2) // 80 ms transient, followed by silence.
  feed(3,0)
  assert.equal(voices,0)
  feed(5,.2) // Sustained speech is detected even across the chunk boundary.
  assert.equal(voices,1)
  feed(8,0)
  assert.deepEqual(chunks,[12800,12800]) // 400 ms at 16 kHz mono Float32.
}

async function checkFace() {
  const face=load('pet-face.js')
  await face.link(load)
  await face.evaluate()
  const timers=new Map(), words={textContent:''}
  let visible=false
  Object.assign(context,{
    setTimeout(fn,ms){timers.set(fn,ms); return fn},clearTimeout(fn){timers.delete(fn)},
    matchMedia(){return {matches:true,addEventListener(){},removeEventListener(){}}}
  })
  for (const id of ['pet','face','voice','dnd','bubble','console','eyes']) {
    nodes[id]={dataset:{},setAttribute(){},getAnimations:()=>[],style:{setProperty(){},removeProperty(){}}}
  }
  nodes.bubble.querySelector=()=>words
  nodes.bubble.classList={toggle(k,v){visible=v},remove(){visible=false}}
  const panel=face.namespace.createFace(()=>{},()=>{})
  for (const seconds of [6,15]) {
    panel.update({phase:'preview',caption:'预告'})
    assert.ok(visible)
    assert.equal(timers.size,0)
    // Snapshot still in preview at t > 4.2 seconds. Only a state transition ends it.
    panel.update({phase:'preview',caption:'预告',previewLeft:seconds-5})
    assert.ok(visible)
    panel.update({phase:'quiet'})
    assert.ok(!visible)
  }
  panel.update({phase:'thinking',active:true,notice:'已存档：接口联调'})
  assert.equal(nodes.face.dataset.action,'interrupt')
  assert.equal(words.textContent,'已存档：接口联调')
  panel.update({phase:'listening',active:true})
  assert.ok(!visible)
  panel.update({phase:'error',caption:'失败'})
  assert.deepEqual([...timers.values()],[4200])
  for (const fn of timers.keys()) fn()
  assert.ok(!visible)
  panel.close()
}

// Render the real dock, including its shared daily counter and transient MAP backoff.
function checkUsage() {
  const fields={}
  document.createElement=()=>({dataset:{},setAttribute(){},
    querySelector:key=>fields[key]??={setAttribute(){}}})
  nodes.tools.before=()=>{}
  const {createCompanion}=load('companion.js').namespace
  const {partnerUI}=load('partner.js').namespace
  let face
  const ui=partnerUI('tab',()=>'',async()=>{},action=>{
    const dock=createCompanion(action)
    return {update(v){face=v; dock.update(v)}}
  })
  delete document.createElement
  delete nodes.tools.before
  const status=fields.b, hint=fields['.lb-hint span'], connect=fields['[data-partner="connect"]']
  const show=partner=>ui.update({devices:{},partner:{phase:'quiet',...partner}},true)
  show({requests:null})
  assert.equal(status.textContent,'安静陪伴')
  show({requests:0})
  assert.equal(status.textContent,'安静陪伴 · MAP 今日 0 次')
  show({requests:72})
  assert.equal(status.textContent,'安静陪伴 · MAP 今日 72 次')
  assert.equal(face.phase,'quiet')
  assert.ok(!connect.disabled)
  const backoff='MAP 官方限流，请在 30 秒后再试。'
  show({requests:73,backoff})
  assert.equal(hint.textContent,backoff)
  assert.equal(face.phase,'error')
  assert.equal(face.caption,backoff)
  assert.ok(connect.disabled)
  show({requests:73,backoff,quietBackoff:true})
  assert.equal(hint.textContent,backoff)
  assert.ok(connect.disabled)
  assert.equal(face.phase,'quiet')
  assert.ok(!face.caption)
  show({requests:73,backoff,phase:'preview',bubble:'歇一会儿？'})
  assert.equal(face.phase,'preview')
  assert.equal(face.caption,'歇一会儿？')
  assert.equal(hint.textContent,backoff)
  show({requests:73,backoff,phase:'protected'})
  assert.equal(face.phase,'protected')
  assert.equal(face.caption,'')
  show({requests:73,backoff,owner:'pet',pet:'pet',id:'speaking',phase:'speaking',message:'本地朗读中'})
  assert.equal(hint.textContent,backoff)
  assert.equal(face.phase,'speaking')
  assert.equal(face.caption,'本地朗读中')
  assert.ok(!fields['[data-partner="off"]'].hidden && !fields.select.disabled)
  show({requests:73})
  assert.ok(!connect.disabled)
  assert.doesNotMatch(hint.title,/限流/)
  assert.equal(face.phase,'quiet')
  show({requests:74,phase:'error',message:'当前 MAP 账号没有 MiniCPM-V 35B 权限。'})
  assert.match(hint.textContent,/权限/)
  assert.equal(status.textContent,'暂时不可用 · MAP 今日 74 次')
}

// Use the real partner and Web Audio scheduler with a synthetic PCM clock.
async function checkDuplex() {
  let clock=0, port, reader, action, attached=0, timer, info
  const calls=[], sources=[]
  class AudioContext {
    audioWorklet={addModule(){}}
    get currentTime(){ return clock }
    resume(){}
    close(){}
    createMediaStreamSource(){return {connect(n){attached++; return n},disconnect(){}}}
    createBuffer(ch,n,rate){return {duration:n/rate,copyToChannel(){}}}
    createBufferSource(){
      return {connect(){},disconnect(){},start(at){this.at=at; sources.push(this)},stop(){this.stopped=true}}
    }
  }
  class AudioWorkletNode {
    constructor(){this.port=port={postMessage(){},close(){}}}
    connect(){}
    disconnect(){}
  }
  context.window.AudioWorkletNode=AudioWorkletNode
  Object.assign(context,{AudioContext,AudioWorkletNode,URL,AbortController,TextDecoderStream,performance,atob,
    navigator:{mediaDevices:{getUserMedia:async()=>({getAudioTracks:()=>[{}],getTracks:()=>[]})}},
    setTimeout(fn){timer=fn; return fn},clearTimeout(fn){if(timer===fn)timer=null},
    async fetch(url,{headers,body}){
      assert.equal(url,'duplex')
      calls.push([headers['X-Audio'],body?.[0]])
      return {ok:true,body:{pipeThrough:()=>({getReader:()=>({read:()=>new Promise(r=>{reader=r})})})}}
    }})
  const {partnerUI}=load('partner.js').namespace
  const ui=partnerUI('tab',()=>'',async()=>{},cb=>{action=cb; return {update(v){info=v},close(){}}})
  const begin=async(id,reason='')=>{
    ui.update({devices:{},partner:{owner:'tab',id,reason}},true)
    await flush()
  }
  const message=async(type,value)=>{
    reader({value:JSON.stringify({type,value})+'\n'})
    await flush()
  }
  await begin('manual')
  assert.equal(attached,1)
  const frame=n=>port.onmessage({data:new Uint8Array(12800).fill(n).buffer})
  frame(1); frame(2)
  assert.deepEqual(calls,[['open',undefined]])
  await message('ready')
  assert.deepEqual(calls.slice(1),[['frame',1],['frame',2]])
  const pcm=Buffer.alloc(96000).toString('base64')
  await message('audio',pcm)
  await action('interrupt')
  assert.ok(sources[0].stopped && !timer)
  assert.ok(!calls.some(([cmd])=>cmd==='played'))
  await message('listen') // In flight before the interrupt POST.
  await message('audio',pcm)
  assert.equal(sources.length,1)
  await message('resumed')
  for (const t of [0,1.035,2.024,3.074,4.043,5.061]) {
    clock=t
    await message('audio',pcm)
    if (!t) {clock=.081; timer()}
  }
  assert.deepEqual(sources.slice(1).map(s=>Math.round(s.at*1000)),[80,1080,2080,3080,4080,5080])
  assert.equal(calls.filter(([cmd])=>cmd==='played').length,1)
  port.onmessage({data:'voice'})
  assert.ok(sources.every(s=>s.stopped))
  await message('resumed')
  await message('thinking')
  port.onmessage({data:'voice'}) // Cancel the model before it can enqueue audio.
  assert.equal(info.phase,'listening')
  assert.equal(calls.filter(([cmd])=>cmd==='interrupt').length,3)
  await message('text','迟到的旧回复')
  assert.doesNotMatch(info.caption,/旧回复/)
  await message('resumed')
  await message('thinking')
  await message('text','下一句')
  await message('audio',pcm)
  await message('listen')
  clock+=.1
  timer()
  assert.equal(info.phase,'speaking')
  assert.equal(calls.filter(([cmd])=>cmd==='played').length,2)
  ui.update({devices:{},open:true,running:false,protected:true,
    partner:{owner:'tab',id:'manual',phase:'listening',bubble:'已存档：下一步',requests:51,backoff:'MAP 官方限流'}},true)
  assert.ok(info.active)
  assert.equal(info.notice,'已存档：下一步')
  assert.equal(info.requests,51)
  assert.equal(info.phase,'speaking')
  sources.at(-1).onended()
  assert.equal(info.phase,'listening')
  ui.update({devices:{},partner:{owner:'tab',id:'manual',phase:'protected'}},true)
  assert.equal(info.phase,'protected')
  assert.ok(!info.active)
  ui.stop()
  await begin('reminder','phone_question')
  assert.equal(attached,1)
  await message('ready')
  assert.equal(attached,2)
  ui.stop()
  await begin('long-queue')
  port.onmessage({data:'voice'})
  frame(3)
  for (let i=0;i<10;i++) frame(i+4)
  await message('ready')
  assert.deepEqual(calls.slice(-10),[0,0,0,7,8,9,10,11,12,13].map(n=>['frame',n]))
  await message('audio',pcm)
  await message('error','当前 MAP 账号没有 MiniCPM-V 35B 权限。')
  assert.equal(info.phase,'error')
  assert.match(info.caption,/权限/)
  assert.ok(!info.active && sources.at(-1).stopped)
  ui.stop()
  await begin('revoked')
  frame(6)
  ui.close()
  await message('ready')
  assert.ok(!calls.some(([cmd,n])=>cmd==='frame' && n===6))
}

run().then(()=>console.log('ok')).catch(err=>{console.error(err);process.exitCode=1})
