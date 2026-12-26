const TARGET_RATE = 16_000
const MAX_SECONDS = 8
const START_TIMEOUT_MS = 12_000

export class VoiceCapture {
  private stream?: MediaStream
  private context?: AudioContext
  private processor?: ScriptProcessorNode
  private gain?: GainNode
  private chunks: Float32Array[] = []
  private count = 0
  private startedAt = 0
  private onLimit?: () => void
  private cancelled = false

  async start(onLevel: (level: number) => void, onLimit: () => void) {
    this.cancelled = false
    const pendingStream = navigator.mediaDevices.getUserMedia({
      // Keep capture constraints unconstrained. Requiring a mono channel and every DSP
      // feature can make some Windows/browser device stacks wait or reject the stream.
      // The processing context is resampled to 16 kHz below, and only channel zero is used.
      audio: true,
      video: false,
    })
    let timeoutId = 0
    try {
      this.stream = await Promise.race([
        pendingStream.then(stream => {
          if (this.cancelled) stream.getTracks().forEach(track => track.stop())
          return stream
        }),
        new Promise<MediaStream>((_, reject) => {
          timeoutId = window.setTimeout(() => reject(new Error(
            '等待麦克风超时。请检查系统麦克风是否被其他程序占用，再重新点击语音指令。',
          )), START_TIMEOUT_MS)
        }),
      ])
    } catch (error) {
      void pendingStream.then(stream => stream.getTracks().forEach(track => track.stop())).catch(() => {})
      throw error
    } finally {
      window.clearTimeout(timeoutId)
    }
    if (this.cancelled) {
      this.stream.getTracks().forEach(track => track.stop())
      this.stream = undefined
      throw new DOMException('语音录音已取消', 'AbortError')
    }
    try {
      this.context = new AudioContext()
      try {
        await Promise.race([
          this.context.resume(),
          new Promise<void>((_, reject) => {
            timeoutId = window.setTimeout(() => reject(new Error(
              '浏览器未能启动音频设备。请刷新页面并检查系统麦克风输入设备。',
            )), START_TIMEOUT_MS)
          }),
        ])
      } finally {
        window.clearTimeout(timeoutId)
      }
      this.onLimit = onLimit
      this.startedAt = performance.now()
      const source = this.context.createMediaStreamSource(this.stream)
      this.processor = this.context.createScriptProcessor(2048, 1, 1)
      this.gain = this.context.createGain()
      this.gain.gain.value = 0
      this.processor.onaudioprocess = event => {
        const input = event.inputBuffer.getChannelData(0)
        const remaining = Math.floor((MAX_SECONDS * this.context!.sampleRate) - this.count)
        if (remaining <= 0) return
        const saved = input.slice(0, Math.min(input.length, remaining))
        this.chunks.push(saved)
        this.count += saved.length
        let power = 0
        for (const sample of saved) power += sample * sample
        onLevel(Math.sqrt(power / Math.max(1, saved.length)))
        if (this.count >= MAX_SECONDS * this.context!.sampleRate) this.onLimit?.()
      }
      source.connect(this.processor)
      this.processor.connect(this.gain)
      this.gain.connect(this.context.destination)
    } catch (error) {
      await this.dispose()
      throw error
    }
  }

  async stop(): Promise<Blob> {
    const rate = this.context?.sampleRate ?? TARGET_RATE
    const total = this.count
    const merged = new Float32Array(total)
    let offset = 0
    for (const chunk of this.chunks) {
      merged.set(chunk, offset)
      offset += chunk.length
    }
    await this.dispose()
    if (performance.now() - this.startedAt < 200 || total / rate < .2) throw new Error('请说一句至少 0.2 秒的指令')
    const length = Math.floor(total * TARGET_RATE / rate)
    const buffer = new ArrayBuffer(44 + length * 2)
    const view = new DataView(buffer)
    const text = (at: number, value: string) => {
      for (let i = 0; i < value.length; i++) view.setUint8(at + i, value.charCodeAt(i))
    }
    text(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); text(8, 'WAVE')
    text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true)
    view.setUint16(22, 1, true); view.setUint32(24, TARGET_RATE, true)
    view.setUint32(28, TARGET_RATE * 2, true); view.setUint16(32, 2, true)
    view.setUint16(34, 16, true); text(36, 'data'); view.setUint32(40, length * 2, true)
    for (let i = 0; i < length; i++) {
      const source = i * rate / TARGET_RATE
      const lower = Math.min(total - 1, Math.floor(source))
      const upper = Math.min(total - 1, lower + 1)
      const fraction = source - lower
      const sample = Math.max(-1, Math.min(1, merged[lower] * (1 - fraction) + merged[upper] * fraction))
      view.setInt16(44 + i * 2, sample < 0 ? sample * 32768 : sample * 32767, true)
    }
    return new Blob([buffer], { type: 'audio/wav' })
  }

  async cancel() {
    this.cancelled = true
    this.chunks = []
    this.count = 0
    await this.dispose()
  }

  private async dispose() {
    if (this.processor) {
      this.processor.onaudioprocess = null
      this.processor.disconnect()
      this.processor = undefined
    }
    this.gain?.disconnect()
    this.gain = undefined
    this.stream?.getTracks().forEach(track => track.stop())
    this.stream = undefined
    const context = this.context
    this.context = undefined
    this.onLimit = undefined
    if (context && context.state !== 'closed') await context.close()
  }
}
