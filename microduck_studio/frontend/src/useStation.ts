import { useCallback, useEffect, useRef, useState } from 'react'
import { skills } from './SkillIcon'
import { emotions, EmotionAudio } from './emotions'
import { normalizeRobotState, type Diagnostics, type RobotState, type TargetMode } from './telemetry'
import { VoiceCapture } from './voiceCapture'

type Recording = { name: string; size: number; modified: number }
type VoiceStatus = { available: boolean; runtime?: string | null; model?: string; missing?: string[]; sample_rate?: number; max_seconds?: number }
type VoiceEvent = {
  request_id?: string; source?: string; text?: string; intent?: string; status?: string; reason?: string; ts_ms?: number | null
  suggestion?: string; example?: string; review_ms?: number
}

async function within<T>(promise: Promise<T>, timeoutMs: number): Promise<T | undefined> {
  let timer = 0
  try {
    return await Promise.race([
      promise,
      new Promise<undefined>(resolve => { timer = window.setTimeout(() => resolve(undefined), timeoutMs) }),
    ])
  } finally {
    window.clearTimeout(timer)
  }
}

async function microphoneDiagnostic() {
  const details = [window.isSecureContext ? '安全页面' : '非安全页面']
  try {
    const permission = await within(navigator.permissions.query({ name: 'microphone' as PermissionName }), 1200)
    details.push(permission ? '浏览器权限 ' + permission.state : '浏览器权限查询超时')
  } catch {
    details.push('浏览器未提供权限状态')
  }
  try {
    const devices = await within(navigator.mediaDevices.enumerateDevices(), 1200)
    if (!devices) details.push('输入设备查询超时')
    else details.push('检测到 ' + devices.filter(device => device.kind === 'audioinput').length + ' 个输入设备')
  } catch {
    details.push('无法枚举输入设备')
  }
  return details.join('，')
}

export const limits = {
  slow: [0.2, 0.15, 0.5],
  normal: [0.3, 0.25, 0.8],
  fast: [0.4, 0.3, 1.2],
}
type Gear = keyof typeof limits
const headBindings: Record<string, [number, number]> = {
  KeyI: [0, .1], KeyK: [0, -.1], ArrowUp: [1, -.1], ArrowDown: [1, .1],
  ArrowLeft: [2, .1], ArrowRight: [2, -.1], KeyJ: [3, -.1], KeyL: [3, .1],
}

async function post(path: string, data?: object) {
  const response = await fetch('/api/' + path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  })
  if (!response.ok) throw new Error((await response.json()).detail || response.statusText)
  return response.json()
}

export function useStation() {
  const feed = useRef<RobotState | null>(null)
  const [state, setState] = useState<RobotState | null>(null)
  const [target, setTarget] = useState<TargetMode>('sim')
  const [connected, setConnected] = useState(false)
  const [online, setOnline] = useState(false)
  const [busy, setBusy] = useState(false)
  const [armed, setArmed] = useState(false)
  const [gear, setGear] = useState<Gear>('slow')
  const [events, setEvents] = useState<{ text: string; time: string }[]>([])
  const [error, setError] = useState('')
  const [diagnostics, setDiagnostics] = useState<Diagnostics>({})
  const [recordings, setRecordings] = useState<Recording[]>([])
  const [replayName, setReplayName] = useState('')
  const [speed, setSpeed] = useState(1)
  const [recording, setRecording] = useState(false)
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus>({ available: false })
  const [voiceStarting, setVoiceStarting] = useState(false)
  const [voiceRecording, setVoiceRecording] = useState(false)
  const [voiceBusy, setVoiceBusy] = useState(false)
  const [voiceLevel, setVoiceLevel] = useState(0)
  const [voiceProblem, setVoiceProblem] = useState('')
  const [voiceEvent, setVoiceEvent] = useState<VoiceEvent | null>(null)
  const voiceCapture = useRef<VoiceCapture | null>(null)
  const voiceFinish = useRef<() => void>(() => {})
  const voiceRequest = useRef<AbortController | null>(null)
  const clearReview = useCallback(() => {
    setVoiceEvent(event => event?.status === 'suggested' ? null : event)
  }, [])
  useEffect(() => {
    if (voiceEvent?.status !== 'suggested') return
    const timer = window.setTimeout(() => {
      setVoiceEvent(current => current === voiceEvent
        ? { ...current, status: 'cancelled', reason: '确认已超时，可以重新说一次' } : current)
    }, voiceEvent.review_ms ?? 10000)
    return () => window.clearTimeout(timer)
  }, [voiceEvent])

  const cancelVoice = useCallback(() => {
    clearReview()
    const capture = voiceCapture.current
    voiceCapture.current = null
    voiceFinish.current = () => {}
    voiceRequest.current?.abort()
    voiceRequest.current = null
    setVoiceRecording(false)
    setVoiceStarting(false)
    setVoiceBusy(false)
    setVoiceLevel(0)
    if (capture) void capture.cancel()
  }, [clearReview])
  const [pressed, setPressed] = useState<string[]>([])
  const [chirping, setChirping] = useState(false)
  const chirp = useRef<HTMLAudioElement | null>(null)
  const inputs = useRef(new Map<string, string>())
  const velocity = useRef([0, 0, 0])
  const [emotionAudio] = useState(() => new EmotionAudio())
  // Neck, head pitch/yaw/roll, trunk roll/pitch in radians, then beak 0..1.
  const poseRef = useRef([0, 0, 0, 0, 0, 0, 0])
  const [pose, setPose] = useState(poseRef.current)
  const socket = useRef<WebSocket | null>(null)
  const live = connected && target !== 'replay'
  const canDrive = live && armed
  const log = useCallback((text: string) => {
    const time = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    setEvents(items => [{ time, text }, ...items].slice(0, 50))
  }, [])
  const report = useCallback((problem: unknown) => {
    const text = problem instanceof Error ? problem.message : String(problem)
    setError(text); log(text)
  }, [log])
  const send = useCallback((payload: object) => {
    const ws = socket.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload))
  }, [])
  const reviewVoice = (confirm: boolean) => {
    if (!canDrive || voiceEvent?.status !== 'suggested' || !voiceEvent.request_id) return
    clearReview()
    send({ type: 'voice_review', request_id: voiceEvent.request_id, confirm })
  }
  const adjust = useCallback((index: number | 'head' | 'all', value = 0) => {
    if (!canDrive) return
    clearReview()
    const next = [...poseRef.current]
    if (typeof index === 'number') next[index] = value
    else next.fill(0, 0, index === 'head' ? 4 : 7)
    poseRef.current = next
    setPose(next)
    const [neck_pitch, head_pitch, head_yaw, head_roll, roll, pitch, open] = next
    if (typeof index === 'string' || index < 4) send({ type: 'head', neck_pitch, head_pitch, head_yaw, head_roll })
    if (index === 4 || index === 5 || index === 'all') {
      send({ type: 'pose', z: 0, roll, pitch, active: !!(roll || pitch) })
    }
    if (index === 6 || index === 'all') send({ type: 'mouth', open })
  }, [canDrive, clearReview, send])
  const refreshRecordings = useCallback(async () => {
    try {
      const response = await fetch('/api/recordings')
      if (!response.ok) return
      const items: Recording[] = await response.json()
      setRecordings(items)
      setReplayName(name => items.some(item => item.name === name) ? name : items[0]?.name ?? '')
    } catch { /* the socket reports gateway outages */ }
  }, [])
  const clear = useCallback(() => {
    inputs.current.clear()
    velocity.current = [0, 0, 0]
    setPressed([])
  }, [])
  const release = useCallback(() => {
    clear()
    send({ type: 'move', vx: 0, vy: 0, vyaw: 0 })
    if (poseRef.current[4] || poseRef.current[5]) adjust('all')
    else adjust(6, 0)
  }, [adjust, clear, send])

  useEffect(() => {
    let closed = false
    let retry: number
    const open = () => {
      const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws')
      socket.current = ws
      ws.onopen = () => {
        if (closed) return
        setOnline(true); setError('')
        void refreshRecordings()
      }
      ws.onmessage = event => {
        if (closed) return
        const message = JSON.parse(event.data)
        if (message.type === 'state') {
          const next = normalizeRobotState(message.data)
          if (next) {
            feed.current = next
            emotionAudio.sync(next)
          }
        }
        if (message.type === 'session') {
          setConnected(Boolean(message.connected))
          setArmed(Boolean(message.armed))
          if (!message.armed) { cancelVoice(); clear(); emotionAudio.stop() }
          if (message.speed_gear in limits) setGear(message.speed_gear)
          if (message.target?.target_type) setTarget(message.target.target_type)
          if (message.target?.recording) setReplayName(message.target.recording)
          if (!message.connected && !message.is_replay) {
            feed.current = null
            setState(null)
          }
        }
        if (message.type === 'event') {
          if (message.level === 'error') {
            if (message.code === 'RPC_ERROR' && !feed.current?.skill) emotionAudio.stop()
            report(message.message)
          }
          else log(message.message)
        }
        if (message.type === 'rpc_result') {
          if (message.data?.accepted === false) report(message.data.reason || '指令未被接受')
          else if (message.method === 'robot.do' || message.method === 'robot.sound') log(message.method + ' 已接收')
          else log(message.method + ' 已执行')
        }
        if (message.type === 'voice_event') {
          setVoiceEvent(message)
          if (message.status === 'refused' || message.status === 'unrecognized') {
            if (message.reason) log('语音指令：' + message.reason)
          }
        }
        if (message.type === 'recording') {
          setRecording(message.active)
          if (!message.active) void refreshRecordings()
        }
      }
      ws.onclose = () => {
        if (closed) return
        clear()
        cancelVoice()
        emotionAudio.stop()
        setOnline(false); setConnected(false); setArmed(false)
        setRecording(false); setState(null); setDiagnostics({})
        feed.current = null
        report('与上位机网关的连接已中断，正在重连')
        retry = window.setTimeout(open, 2000)
      }
    }
    open()
    // The model reads every incoming frame. Refresh text separately so that
    // each telemetry packet doesn't rebuild the controls or the WebGL scene.
    const readout = window.setInterval(() => setState(feed.current), 100)
    return () => {
      closed = true
      window.clearInterval(readout)
      window.clearTimeout(retry)
      emotionAudio.stop()
      socket.current?.close()
    }
  }, [cancelVoice, clear, emotionAudio, log, refreshRecordings, report])

  useEffect(() => {
    let cancelled = false
    async function update() {
      try {
        const response = await fetch('/api/diagnostics')
        if (!response.ok) return
        const diag: Diagnostics = await response.json()
        if (cancelled) return
        setDiagnostics(diag)
        setRecording(Boolean(diag.recording))
      } catch { /* reconnect via WebSocket */ }
    }
    if (online) void update()
    const timer = window.setInterval(() => { if (online) void update() }, 2000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [online, connected, target])

  useEffect(() => {
    if (!online) return
    let cancelled = false
    fetch('/api/voice/status').then(response => response.ok ? response.json() : null)
      .then(value => { if (!cancelled && value) setVoiceStatus(value) })
      .catch(() => { if (!cancelled) setVoiceStatus({ available: false }) })
    return () => { cancelled = true }
  }, [online])

  const stopVoice = useCallback(async () => {
    const capture = voiceCapture.current
    if (!capture || !voiceRecording) return
    voiceCapture.current = null
    voiceFinish.current = () => {}
    setVoiceRecording(false); setVoiceBusy(true); setVoiceLevel(0)
    const controller = new AbortController()
    voiceRequest.current = controller
    try {
      const audio = await capture.stop()
      const response = await fetch('/api/voice/recognize', {
        method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: audio, signal: controller.signal,
      })
      const data = await response.json()
      if (!response.ok) throw new Error(data.detail || response.statusText)
      if (voiceRequest.current !== controller) return
      setVoiceProblem('')
      setVoiceEvent({ ...data, source: 'host_voice' })
      if (data.status === 'refused' && data.reason) log('语音指令：' + data.reason)
    } catch (problem) {
      if (voiceRequest.current === controller && !controller.signal.aborted) {
        setVoiceProblem(problem instanceof Error ? problem.message : String(problem))
        report(problem)
      }
    } finally {
      if (voiceRequest.current === controller) {
        voiceRequest.current = null
        setVoiceBusy(false)
      }
    }
  }, [log, report, voiceRecording])

  voiceFinish.current = () => { void stopVoice() }
  const startVoice = useCallback(async () => {
    if (!live || !online || !voiceStatus.available || voiceCapture.current || voiceRecording || voiceBusy) return
    if (!navigator.mediaDevices?.getUserMedia) {
      const problem = new Error('当前页面无法访问麦克风，请使用 Edge 或 Chrome 打开本机上位机')
      setVoiceProblem(problem.message)
      report(problem)
      return
    }
    if (canDrive) release()
    const capture = new VoiceCapture()
    voiceCapture.current = capture
    setVoiceProblem('')
    setVoiceStarting(true)
    try {
      await capture.start(level => setVoiceLevel(level), () => window.setTimeout(() => voiceFinish.current(), 0))
      if (voiceCapture.current !== capture) return
      setVoiceStarting(false)
      setVoiceRecording(true)
      setVoiceEvent({ source: 'host_voice', status: 'listening', text: '' })
    } catch (problem) {
      const cancelled = voiceCapture.current !== capture
      if (!cancelled) {
        voiceCapture.current = null
        setVoiceStarting(false)
      }
      await capture.cancel()
      if (!cancelled) {
        if (problem instanceof Error && problem.message.includes('等待麦克风超时')) {
          const initial = new Error(problem.message + '（正在检查浏览器权限和输入设备）')
          setVoiceProblem(initial.message)
          report(initial)
          const diagnostic = await microphoneDiagnostic()
          const failure = new Error(problem.message + '（' + diagnostic + '）')
          setVoiceProblem(failure.message)
          report(failure)
        } else {
          const failure = problem instanceof Error && problem.name === 'NotAllowedError'
            ? new Error('麦克风权限被拒绝，请允许本机页面使用麦克风')
            : problem instanceof Error ? problem : new Error(String(problem))
          setVoiceProblem(failure.message)
          report(failure)
        }
      }
    }
  }, [canDrive, live, online, release, report, voiceBusy, voiceRecording, voiceStatus.available])

  useEffect(() => () => {
    void voiceCapture.current?.cancel()
    voiceRequest.current?.abort()
  }, [])

  const connect = async (mode: TargetMode = target) => {
    if (busy || !online) return
    setError('')
    setBusy(true)
    try {
      if (mode === 'replay') {
        if (!replayName) throw new Error('请先选择一段录制')
        await post('replay/start', { name: replayName, speed })
        log('开始回放 ' + replayName)
      } else {
        const response = await fetch('/api/targets')
        if (!response.ok) throw new Error('无法读取网关连接配置')
        const targets: { target_type: string }[] = await response.json()
        const destination = targets.find(item => item.target_type === mode)
        if (!destination) throw new Error('没有对应的连接配置')
        await post('session/connect', destination)
        log('已连接，当前为只读模式')
      }
    } catch (e) { report(e) } finally { setBusy(false) }
  }
  const disconnect = async () => {
    cancelVoice()
    if (canDrive) release()
    setBusy(true)
    try {
      if (recording) await post('recordings/stop')
      await post(target === 'replay' ? 'replay/stop' : 'session/disconnect')
      log('已断开')
    } catch (e) { report(e) } finally { setBusy(false) }
  }
  const toggleRecording = async () => {
    try {
      const result = await post(recording ? 'recordings/stop' : 'recordings/start')
      if (result.path) setReplayName(result.path.split(/[\\/]/).pop())
      log(recording ? '录制已保存' : '开始录制遥测')
    } catch (e) { report(e) }
  }
  const selectGear = (value: Gear) => {
    setGear(value)
    if (live) send({ type: 'gear', gear: value })
  }
  const rpc = useCallback((method: string, params: object = {}) => {
    clearReview()
    if (['robot.init', 'robot.rest', 'sim.reset'].includes(method)) {
      poseRef.current = poseRef.current.map(() => 0)
      setPose(poseRef.current)
      emotionAudio.stop()
    }
    if (method === 'robot.stop') emotionAudio.stop()
    send({ type: 'rpc', method, params })
  }, [clearReview, emotionAudio, send])
  const stop = useCallback(() => {
    if (!live) return
    if (canDrive) release()
    rpc('robot.stop')
  }, [live, canDrive, release, rpc])
  const toggleArm = useCallback(() => {
    if (!live) return
    if (armed) release()
    send({ type: 'arm', armed: !armed, initialize: !armed })
    if (!armed) {
      poseRef.current = poseRef.current.map(() => 0)
      setPose(poseRef.current)
    }
  }, [armed, live, release, send])
  useEffect(() => {
    setChirping(false)
    if (!canDrive || target !== 'sim') return
    const audio = new Audio('/assets/sounds/chirp.wav')
    chirp.current = audio
    audio.onplaying = () => setChirping(true)
    audio.onended = () => setChirping(false)
    return () => {
      chirp.current = null
      audio.onplaying = audio.onended = null
      audio.pause()
    }
  }, [canDrive, target])
  const skill = useCallback((action: string) => {
    if (!canDrive) return
    setError('')
    if (action !== 'chirp') {
      if (target === 'sim' && feed.current?.skill) {
        report('上一个动作尚未结束，请等动作完成后再试')
        return
      }
      if (target === 'sim' && emotions.has(action)) {
        const current = feed.current
        if (!current || current.paused || current.safety.limp || current.safety.fallen) {
          report(current?.paused ? '仿真已暂停，请先继续' : current?.safety.fallen ? '请先复位站立' : '请先使能')
          return
        }
        emotionAudio.play(action, report)
      }
      rpc('robot.do', { skill: action })
      return
    }
    rpc('robot.sound', { tag: 'chirp' })
    // Play in the initiating click/keydown. Waiting for the broadcast RPC
    // reply loses user activation and would play on every connected console.
    const audio = chirp.current
    if (target !== 'sim' || !audio) return
    audio.currentTime = 0
    void audio.play().catch(e => {
      if (audio !== chirp.current || e.name === 'AbortError') return
      setChirping(false)
      report(e.name === 'NotAllowedError' ? '浏览器禁止播放鸣叫，请允许本站播放声音' : '无法播放鸣叫，请检查音效文件是否已加载')
    })
  }, [canDrive, emotionAudio, report, rpc, target])

  // Pointer capture and keyboard input share the same velocity ramp.
  const press = useCallback((source: string, key?: string) => {
    if (key && canDrive) {
      clearReview()
      inputs.current.set(source, key)
    } else if (!inputs.current.delete(source)) return
    setPressed(Array.from(inputs.current.values()))
  }, [canDrive, clearReview])
  useEffect(() => {
    if (!live) return
    const down = (event: KeyboardEvent) => {
      if (event.code === 'Space') {
        event.preventDefault()
        if (!event.repeat) stop()
        return
      }
      if (event.repeat || event.ctrlKey || event.altKey || event.metaKey || event.target instanceof HTMLSelectElement
        || document.querySelector('dialog[open]')) return
      if (event.target instanceof HTMLInputElement && (event.target.type !== 'range' || event.code.startsWith('Arrow'))) return
      const code = event.code
      if (code === 'KeyT') {
        if (armed) release()
        if (armed) rpc('robot.enable', { on: false })
        send({ type: 'arm', armed: !armed, enable: !armed })
        return
      }
      if (code === 'Backspace' && target === 'sim') {
        event.preventDefault()
        rpc('sim.reset', { keyframe: 'STAND' })
      }
      if (!canDrive) return
      if (/^Key[QWEASD]$/.test(code)) press(code, code.slice(3))
      if (code === 'KeyR') rpc('robot.init')
      if (code === 'KeyM') adjust(6, 1)
      const action = skills.find(([key]) => code === (key === 'G' ? 'KeyG' : 'Digit' + key))
      if (action) skill(action[1])
      if (code === 'KeyC' || headBindings[code]) {
        event.preventDefault()
        if (code === 'KeyC') adjust('head')
        else {
          const [index, step] = headBindings[code]
          const max = index === 3 ? .5 : 1.4
          adjust(index, Math.max(-max, Math.min(max, poseRef.current[index] + step)))
        }
      }
    }
    const up = (event: KeyboardEvent) => {
      press(event.code)
      if (canDrive && event.code === 'KeyM') adjust(6, 0)
    }
    const blur = () => { if (canDrive) release() }
    const hide = () => { if (document.hidden) blur() }
    window.addEventListener('keydown', down)
    window.addEventListener('keyup', up)
    window.addEventListener('blur', blur)
    document.addEventListener('visibilitychange', hide)
    const timer = window.setInterval(() => {
      if (!canDrive || voiceStarting || voiceRecording || voiceBusy) return
      const k = new Set(inputs.current.values())
      const goal = [Number(k.has('W')) - Number(k.has('S')), Number(k.has('A')) - Number(k.has('D')), Number(k.has('Q')) - Number(k.has('E'))]
      velocity.current = velocity.current.map((v, i) => v + Math.max(-.035, Math.min(.035, goal[i] * limits[gear][i] - v)))
      const [vx, vy, vyaw] = velocity.current
      if (!k.size && vx === 0 && vy === 0 && vyaw === 0) return
      send({ type: 'move', vx, vy, vyaw })
    }, 20)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('keydown', down)
      window.removeEventListener('keyup', up)
      window.removeEventListener('blur', blur)
      document.removeEventListener('visibilitychange', hide)
    }
  }, [adjust, armed, canDrive, live, gear, press, release, rpc, send, skill, stop, target,
    voiceStarting, voiceRecording, voiceBusy])

  return { feed, state, target, setTarget, connected, online, busy, armed, live, canDrive, gear, events, error, setError,
    clear,
    diagnostics, recordings, replayName, setReplayName, speed, setSpeed, recording, pressed, refreshRecordings, connect,
    voiceStatus, voiceStarting, voiceRecording, voiceBusy, voiceLevel, voiceProblem, voiceEvent, startVoice, stopVoice, reviewVoice,
    disconnect, toggleRecording, selectGear, rpc, stop, toggleArm, skill, chirping, press, pose, adjust }
}
