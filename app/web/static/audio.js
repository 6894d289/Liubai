// One short realtime session. The browser handles AEC and sample-rate
// conversion; playout stays at device rate for both 24 kHz speech synthesizers.
export function createAudio({onChunk, onSpeaking, onVoice, onError, onLevel}) {
  let capture, output, mic, input, node, started = false, closed = false
  const queue = new Set()
  // Absorb small arrival-time variations once per burst, never per packet.
  const lead = .08
  let tail = 0, startTimer
  let ear, mouth, animation, level = 0

  // Sample the playing signal, not the model's queued packets. The mic tap
  // has no output connection and is used only while listening.
  function meter() {
    ear = capture.createAnalyser()
    mouth = output.createAnalyser()
    ear.fftSize = 512
    mouth.fftSize = 1024
    input.connect(ear)
    mouth.connect(output.destination)
    const samples = new Float32Array(mouth.fftSize)
    let next = 0
    function tick(now) {
      if (closed) return
      animation = requestAnimationFrame(tick)
      if (now < next) return
      next = now + 30
      const tap = queue.size ? mouth : ear
      const count = tap.fftSize
      tap.getFloatTimeDomainData(samples)
      let power = 0
      for (let i = 0; i < count; i++) power += samples[i] * samples[i]
      const rms = Math.sqrt(power / count) || 0
      const target = Math.min(1, Math.max(0, rms - .005) * 8)
      if (!target && !level) return
      level += (target - level) * (target > level ? .68 : .3)
      if (level < .005) level = 0
      onLevel(level)
    }
    animation = requestAnimationFrame(tick)
  }

  function speaking(value) {
    if (!value) node?.port.postMessage(false)
    level = 0
    onLevel?.(0)
    onSpeaking(value)
  }

  function interrupt() {
    if (!queue.size) return
    clearTimeout(startTimer)
    for (const source of queue) {
      source.onended = null
      source.stop()
      source.disconnect()
    }
    queue.clear()
    tail = 0
    speaking(false)
  }

  function close() {
    if (closed) return
    closed = true
    if (animation != null) cancelAnimationFrame(animation)
    if (!queue.size) onLevel?.(0)
    interrupt()
    mic?.getTracks().forEach(track => track.stop())
    input?.disconnect()
    mouth?.disconnect()
    node?.disconnect()
    node?.port.close()
    capture?.close()
    output?.close()
  }

  function failed() {
    if (closed) return
    close()
    onError('麦克风已断开或音频处理已停止，请检查设备后重新连接。')
  }

  async function open() {
    if (closed || capture) throw new Error('请重新发起实时语音。')
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode)
      throw new Error('此浏览器不支持实时收音，请用 Chrome 打开本地工作台。')
    let timer
    try {
      capture = new AudioContext({sampleRate: 16000, latencyHint: 'interactive'})
      output = new AudioContext({latencyHint: 'interactive'})
      // Resume synchronously from the click. Do not hold the mic open if
      // autoplay is blocked on a subsequent event wake.
      const ready = Promise.race([
        Promise.all([capture.resume(), output.resume(),
          capture.audioWorklet.addModule(new URL('./audio-worklet.js', import.meta.url))]),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('音频未就绪，请点击主工作台的开始对话。')), 5000)
        })
      ])
      const permission = navigator.mediaDevices.getUserMedia({
        audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}
      }).then(stream => {
        if (closed) {
          stream.getTracks().forEach(track => track.stop())
          return
        }
        mic = stream
        mic.getAudioTracks()[0].onended = failed
      })
      await Promise.all([ready, permission])
      if (closed) throw new Error('已结束实时语音。')
      input = capture.createMediaStreamSource(mic)
      node = new AudioWorkletNode(capture, 'liubai-capture',
        {channelCount: 1, channelCountMode: 'explicit', outputChannelCount: [1]})
      node.onprocessorerror = failed
      node.port.onmessage = ({data}) => {
        if (closed) return
        if (data !== 'voice') return onChunk(data)
        onVoice()
      }
    } catch (error) {
      close()
      if (error.name === 'NotAllowedError') throw new Error('未获麦克风权限，请在浏览器中允许本地工作台使用麦克风。')
      if (error.name === 'Error') throw error
      throw new Error('无法启动音频，请检查麦克风是否可用，或改用文字和按键。')
    } finally {
      clearTimeout(timer)
    }
  }

  function start() {
    if (closed || started) return
    started = true
    if (onLevel) meter()
    input.connect(node).connect(capture.destination)
  }

  function play(buffer) {
    if (closed || !started || !buffer.byteLength) return
    const samples = new Float32Array(buffer)
    const source = output.createBufferSource()
    source.buffer = output.createBuffer(1, samples.length, 24000)
    source.buffer.copyToChannel(samples, 0)
    source.connect(mouth || output.destination)
    source.onended = () => {
      source.disconnect()
      if (queue.delete(source) && !queue.size) {
        clearTimeout(startTimer)
        speaking(false)
      }
    }
    const first = !queue.size
    const at = first ? output.currentTime + lead : Math.max(output.currentTime, tail)
    source.start(at)
    tail = at + source.buffer.duration
    queue.add(source)
    if (first) {
      // Filter short noise during the lead time too, but don't count a
      // buffered reminder as spoken until the output clock reaches it.
      node.port.postMessage(true)
      startTimer = setTimeout(function startedPlaying() {
        if (!queue.size || closed) return
        const remaining = at - output.currentTime
        if (remaining > 0) startTimer = setTimeout(startedPlaying, Math.ceil(remaining * 1000))
        else speaking(true)
      }, lead * 1000)
    }
  }

  return {open, start, play, interrupt, close, pending: () => queue.size > 0}
}
