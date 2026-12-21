// The local recognizer receives 200 ms of 16 kHz mono Float32 at a time.
// The interruption detector runs independently on each 20 ms slice.
const chunkSamples = sampleRate / 5

class LiubaiCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.samples = new Float32Array(chunkSamples)
    this.index = this.energy = this.voiced = 0
    this.floor = .002
    this.port.onmessage = ({data}) => {
      this.playing = data
      this.voiced = 0
    }
  }

  level(rms) {
    // During playout reject residual echo and short knocks (under 100 ms).
    // This gate only controls interruption, never which samples are sent.
    const threshold = this.playing ? Math.max(.016, 4*this.floor) : Math.max(.007, 3*this.floor)
    if (rms >= threshold) {
      this.voiced++
      if (this.voiced === (this.playing ? 5 : 3) || this.voiced % 10 === 0) this.port.postMessage('voice')
    } else {
      this.voiced = 0
      this.floor += .03 * (Math.min(.012, rms) - this.floor)
    }
  }

  process(inputs) {
    const mono = inputs[0]?.[0]
    if (!mono) return true
    for (const x of mono) {
      this.samples[this.index++] = x
      this.energy += x * x
      if (this.index % 320 === 0) {
        this.level(Math.sqrt(this.energy / 320))
        this.energy = 0
      }
      if (this.index === this.samples.length) {
        const unit = this.samples.buffer
        this.port.postMessage(unit, [unit])
        this.samples = new Float32Array(chunkSamples)
        this.index = 0
      }
    }
    return true // output stays silent; never monitor the local mic
  }
}

registerProcessor('liubai-capture', LiubaiCapture)
