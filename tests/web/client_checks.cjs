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
    'cameraTools shade canvas hud stamp expand mirrorStatus recent capabilities reviewAgreement').split(' ')) {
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
    modules.set(name,new vm.SourceTextModule(source,{context,identifier:name}))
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
  await click('model_off')
  assert.equal(commands('model_off').length,1)
  push({recent:[{id:'result',source:'clock',basis:'minicpm',signals:[],evidence:['event1'],
    review:{...review,simulated:false,final:'wait',usage:{prompt_tokens:220,completion_tokens:35}}}]})
  await click('entry:result')
  assert.match(nodes.modal.innerHTML,/模型建议等待，最终等待。.*输入 220 .*输出 35 token/)
  await click('close')
  push({model:{configured:false},boardConnected:false})
  assert.match(nodes.capabilities.innerHTML,/未接入.*未连接/s)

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
}
run().then(()=>console.log('ok')).catch(err=>{console.error(err);process.exitCode=1})
