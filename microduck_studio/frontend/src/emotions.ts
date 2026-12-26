import type { RobotState } from './telemetry'

export const emotions = new Map([
  ['yes', '点头'], ['yes_fast', '快速点头'], ['no', '摇头'],
  ['curious', '好奇'], ['mmh', '疑惑'], ['laugh', '大笑'],
  ['excited', '兴奋'], ['mock', '调皮'], ['defiant', '不服气'],
  ['impatient', '不耐烦'], ['angry', '生气'], ['sad', '难过'],
  ['devastated', '沮丧坐下'],
])

// Only the initiating console plays a sound. Follow the simulation clock
// through a pause, single step, early stop, or a slower than realtime run.
export class EmotionAudio {
  private active?: { name: string; audio: HTMLAudioElement; started: boolean; paused: boolean }

  stop() {
    this.active?.audio.pause()
    this.active = undefined
  }

  play(name: string, report: (message: string) => void) {
    this.stop()
    const audio = new Audio('/api/emotions/' + name + '.wav')
    this.active = { name, audio, started: false, paused: false }
    void audio.play().catch(e => {
      if (this.active?.audio !== audio || e.name === 'AbortError') return
      this.stop()
      report('无法播放表情音效，请检查浏览器的声音权限和本地音效文件')
    })
  }

  sync(state: RobotState) {
    const current = this.active
    if (!current) return
    const { name, audio } = current
    if (state.skill !== name) {
      if (current.started) this.stop()
      return
    }
    current.started = true
    const time = state.skillElapsed ?? 0
    if (time >= audio.duration || audio.ended) {
      this.stop()
      return
    }
    if (audio.readyState && Math.abs(audio.currentTime - time) > .12) audio.currentTime = time
    if (current.paused === !!state.paused) return
    current.paused = !!state.paused
    if (current.paused) audio.pause()
    else void audio.play().catch(e => {
      if (this.active?.audio === audio && e.name !== 'AbortError') this.stop()
    })
  }
}
