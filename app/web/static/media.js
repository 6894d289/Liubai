// A page holds at most one decode in flight. The public player waits for the visible canvas.
const $ = id => document.getElementById(id)
const paint = () => new Promise(resolve => requestAnimationFrame(resolve))

export function coordinates(canvas, x, y) {
  const b = canvas.getBoundingClientRect()
  const scale = Math.min(b.width / canvas.width, b.height / canvas.height)
  const w = scale * canvas.width, h = scale * canvas.height
  const u = (x - b.left - (b.width-w)/2)/w
  const v = (y - b.top - (b.height-h)/2)/h
  return u >= 0 && u <= 1 && v >= 0 && v <= 1 ? [u, v] : null
}

function draw(canvas, image, meta, boxes) {
  canvas.width = image.width
  canvas.height = image.height
  const ctx = canvas.getContext('2d', {alpha: false})
  ctx.drawImage(image, 0, 0)
  for (const [box, color] of [[meta.dock, '#ffd276'], [boxes && meta.phone, '#3feeb1']]) {
    if (!box) continue
    const [x, y, w, h] = box
    ctx.strokeStyle = color
    ctx.lineWidth = 2
    ctx.strokeRect(x*canvas.width, y*canvas.height, w*canvas.width, h*canvas.height)
  }
  canvas.dataset.index = meta.index
  canvas.dataset.pts = meta.pts ?? ''
  canvas.dataset.n = meta.n
  canvas.hidden = false
  $('shade').hidden = true
}

export class Frames {
  constructor(tab, post, failed) {
    this.tab = tab
    this.post = post
    this.failed = failed
    this.ticket = 0
  }

  clear() {
    this.ticket++
    this.pending?.abort()
    this.pending = this.newest = null
    const canvas = $('canvas')
    if (canvas && !canvas.hidden) {
      canvas.width = 0
      canvas.hidden = true
      delete canvas.dataset.index
      delete canvas.dataset.n
      delete canvas.dataset.pts
      if ($('shade')) $('shade').hidden = false
    }
  }

  update(meta, isSample, boxes) {
    if (!meta || document.hidden || !$('canvas')) {
      if (this.pending || this.newest || $('canvas')?.dataset.n) this.clear()
      return
    }
    this.newest = {meta, isSample, boxes}
    if (!this.pending && $('canvas').dataset.n !== String(meta.n)) this.decode(this.newest)
  }

  async decode({meta, isSample, boxes}) {
    const ticket = ++this.ticket
    const ctrl = this.pending = new AbortController()
    let image
    try {
      const reply = await fetch(`frame?tab=${this.tab}&n=${meta.n}`,
        {cache: 'no-store', signal: ctrl.signal})
      if (reply.status === 410 && !isSample) return
      if (!reply.ok) throw new Error('画面已失效')
      image = await createImageBitmap(await reply.blob())
      const canvas = $('canvas')
      if (ticket !== this.ticket || document.hidden || !canvas ||
          (!isSample && this.newest?.meta.n !== meta.n)) return
      draw(canvas, image, meta, boxes)
      if (isSample) {
        // A rendering opportunity separates drawing and acknowledgement. Hidden pages never ack.
        await paint()
        await paint()
        if (ticket !== this.ticket || document.hidden || !canvas.isConnected ||
            !canvas.getClientRects().length || canvas.dataset.n !== String(meta.n)) return
        await this.post({op: 'rendered', key: reply.headers.get('X-Frame-Key'),
                         n: meta.n, index: meta.index, pts: meta.pts})
      }
    } catch (error) {
      if (ticket === this.ticket && error.name !== 'AbortError') this.failed(isSample)
    } finally {
      image?.close()
      if (this.ticket === ticket) {
        this.pending = null
        if (this.newest && this.newest.meta.n !== meta.n) this.decode(this.newest)
      }
    }
  }
}

// The mirror is local to the tab and never sends input to a device.
const gaze = {x: 0, y: 0, light: 85}
export function center() {
  gaze.x = gaze.y = 0
  syncFace()
}
export function syncFace() {
  if (!$('eyes')) return
  const {x, y, light} = gaze
  $('pointer').style.left = 50+x*1.46+'%'
  $('pointer').style.top = 50-y*2.15+'%'
  $('eyes').style.transform = `translate(${x*.86}px, ${-y*1.12}px)`
  $('coords').textContent = `X ${x}°  Y ${y}°`
  $('monitor').style.opacity = light/100
  $('pct').value = light+'%'
  $('light').value = light
}
export function setupPad() {
  const pad = $('axis')
  if (!pad) return
  function set(x, y) {
    gaze.x = Math.max(-30, Math.min(30, Math.round(x)))
    gaze.y = Math.max(-20, Math.min(20, Math.round(y)))
    syncFace()
  }
  function drag(e) {
    const b = pad.getBoundingClientRect()
    set(((e.clientX-b.left)/b.width-.5)*68, (.5-(e.clientY-b.top)/b.height)*46)
  }
  pad.onpointerdown = e => { pad.setPointerCapture(e.pointerId); drag(e) }
  pad.onpointermove = e => { if (pad.hasPointerCapture(e.pointerId)) drag(e) }
  pad.onkeydown = e => {
    const d = {ArrowLeft:[-2,0], ArrowRight:[2,0], ArrowDown:[0,-2],
               ArrowUp:[0,2], Home:[-gaze.x,-gaze.y]}[e.key]
    if (d) { e.preventDefault(); set(gaze.x+d[0], gaze.y+d[1]) }
  }
  $('light').oninput = e => { gaze.light = Number(e.target.value); syncFace() }
  syncFace()
}
