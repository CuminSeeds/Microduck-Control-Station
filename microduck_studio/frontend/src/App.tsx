import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  Activity, ArrowDown, ArrowLeft, ArrowRight, ArrowUp, BatteryMedium, Box, Cable, Check, ChevronDown,
  ChevronUp, CirclePower, Cpu, FlaskConical,
  Focus, Gamepad2, Gauge, Grid2x2, History, Keyboard, Layers, LocateFixed, LockKeyhole, LockKeyholeOpen,
  Maximize, Minimize, Mic, Mouse, Orbit, OctagonPause, Pause, Play, Plug, RefreshCcw,
  RotateCcw, RotateCw, ScrollText, Smile, Square, Undo2, Unplug, X, type LucideIcon,
} from 'lucide-react'
import { Scene, type ViewMode } from './Scene'
import { SkillIcon, skills } from './SkillIcon'
import { emotions } from './emotions'
import { limits, useStation } from './useStation'
import type { RobotState, TargetMode } from './telemetry'

type Station = ReturnType<typeof useStation>
const tabs = [
  ['drive', '操控', Gamepad2], ['express', '表情', Smile], ['sim', '仿真', FlaskConical],
  ['data', '遥测', Activity], ['replay', '回放', History],
] as const
type Tab = typeof tabs[number][0]
const views = [['free', '自由观察', Box], ['follow', '跟随视角', Focus], ['orbit', '自动环视', Orbit]] as const
const directions = [
  ['Q', '左转', RotateCcw], ['W', '前进', ArrowUp], ['E', '右转', RotateCw],
  ['A', '左移', ArrowLeft], ['S', '后退', ArrowDown], ['D', '右移', ArrowRight],
] as const
const gears = [['slow', '安全'], ['normal', '标准'], ['fast', '快速']] as const
const joints = ['左髋偏航', '左髋侧倾', '左髋俯仰', '左膝', '左踝', '颈部', '头部俯仰', '头部偏航', '头部侧倾', '鸭嘴', '右髋偏航', '右髋侧倾', '右髋俯仰', '右膝', '右踝']
const shortcuts = [
  ['前进 / 后退', 'W S'], ['左移 / 右移', 'A D'], ['左转 / 右转', 'Q E'], ['抬头 / 低头', '↑ ↓'],
  ['转头', '← →'], ['颈部俯仰', 'I K'], ['头部侧倾', 'J L'], ['头部回中', 'C'], ['张嘴', 'M'],
  ['鸣叫', 'G'], ['动作', '1 2 3 4 5'], ['初始化', 'R'], ['切换使能', 'T'], ['仿真复位', 'Backspace'],
  ['切换视角', 'V'], ['急停', 'Space'],
]

function Header({ s, choose }: { s: Station; choose: (t: TargetMode) => void }) {
  const playing = s.target === 'replay'
  const TargetIcon = playing ? History : s.target === 'sim' ? Box : Cable
  return <header className="topbar">
    <div className="brand" aria-label="Microduck Control Station">
      <img src="/assets/brand/microduck.webp" alt=""/>
      <div>Microduck<small>CONTROL STATION</small></div>
    </div>
    <div className="source">
      <label className="select-source">
        <TargetIcon size={17}/>
        <select aria-label="连接目标" value={s.target} disabled={s.connected || s.busy}
          onChange={e => { choose(e.target.value as TargetMode); e.target.blur() }}>
          <option value="sim">本地模拟器</option><option value="real_ssh">真实 Microduck</option><option value="replay">离线回放</option>
        </select>
        <ChevronDown size={15}/>
      </label>
      <button className="connect" onClick={() => s.connected ? s.disconnect() : s.connect()}
        disabled={s.busy || !s.online || (!s.connected && playing && !s.replayName)}>
        {s.connected ? <Unplug/> : playing ? <Play/> : <Plug/>}
        {s.busy ? '处理中' : s.connected ? (playing ? '结束' : '断开') : playing ? '播放' : '连接'}
      </button>
      <span className={'link-status' + (s.connected ? ' linked' : '')}><i/>
        {s.connected ? (playing ? '回放中' : '已连接') : s.online ? '未连接' : '离线'}
      </span>
    </div>
    <div className="session">
      <button className={'record' + (s.recording ? ' recording' : '')} onClick={s.toggleRecording}
        disabled={!s.live && !s.recording} aria-label={s.recording ? '停止录制' : '录制'} title={s.recording ? '停止并保存录制' : '录制遥测'}>
        <i/>{s.recording ? '停止录制' : '录制'}
      </button>
      <button className="arm" disabled={!s.live || s.busy} onClick={s.toggleArm} title={s.armed ? '停止移动并锁定' : '解锁并初始化、使能机器人'}>
        {s.armed ? <LockKeyholeOpen/> : <LockKeyhole/>}{s.armed ? '锁定操控' : '解锁操控'}
      </button>
      <button className="emergency" disabled={!s.live} onClick={s.stop}><OctagonPause/>急停<kbd>Space</kbd></button>
    </div>
  </header>
}

function Tool({ icon: Icon, label, active, onClick }: { icon: LucideIcon; label: string; active?: boolean; onClick: () => void }) {
  return <button aria-pressed={active} title={label} aria-label={label} onClick={onClick}><Icon/></button>
}

function Readout({ state, connected }: { state: RobotState | null; connected: boolean }) {
  return <div className="readout">
    <div className="stat-title">
      <i className={!state || !connected ? '' : state.safety.fallen ? 'bad' : 'good'}/>
      {!state || !connected ? '姿态预览' : state.safety.fallen ? '已跌倒' : state.policy === 'roulade' ? '翻滚中' : '姿态平衡'}
      {connected && state && <span>{emotions.get(state.skill ?? '') ?? state.policy}</span>}
    </div>
    <div className="reading">
      <span>位置 <small>m</small></span>
      {['X','Y','Z'].map((label,i) => <div key={label}>{label} <b>{state?.odom.position[i].toFixed(3) ?? '—'}</b></div>)}
    </div>
    <div className="reading" title="指令速度 · X / Y 为 m/s，转向为 rad/s">
      <span>速度 <small>m/s</small></span>
      {['X','Y','ω'].map((label,i) => <div key={label}>{label} <b>{state?.move.applied[i].toFixed(2) ?? '—'}</b></div>)}
    </div>
  </div>
}

function Viewport({ s }: { s: Station }) {
  const [mode, setMode] = useState<ViewMode>('free')
  const [ghost, setGhost] = useState(false)
  const [grid, setGrid] = useState(true)
  const [reset, setReset] = useState(0)
  const [expanded, setExpanded] = useState(false)
  const axes = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    function switchView(e: KeyboardEvent) {
      if (e.code === 'Escape') setExpanded(false)
      if (e.code === 'KeyV' && !e.ctrlKey && !e.altKey && !e.metaKey && !e.repeat && !(e.target instanceof HTMLSelectElement))
        setMode(current => current === 'free' ? 'follow' : current === 'follow' ? 'orbit' : 'free')
    }
    window.addEventListener('keydown', switchView)
    return () => window.removeEventListener('keydown', switchView)
  }, [])
  return <section className={'viewport' + (expanded ? ' expanded' : '')} aria-label="三维视图">
    <Scene feed={s.feed} mode={mode} grid={grid} ghost={ghost} reset={reset} axes={axes}/>
    <div className="viewport-tools">
      <div className="toolbox view-switch" role="group" aria-label="视角">
        {views.map(([id, name, Icon]) =>
          <button key={id} aria-pressed={mode === id} onClick={() => setMode(id)} title={name + ' · V'}>
            <Icon/>{name}
          </button>)}
      </div>
      <div className="toolbox display-tools">
        <Tool icon={Grid2x2} active={grid} label="地面网格" onClick={() => setGrid(!grid)}/>
        <Tool icon={Layers} active={ghost} label="显示目标姿态 Ghost" onClick={() => setGhost(!ghost)}/>
        <Tool icon={LocateFixed} label="视角回中" onClick={() => setReset(n => n + 1)}/>
        <Tool icon={expanded ? Minimize : Maximize} label={expanded ? '退出大图' : '放大视图'} onClick={() => setExpanded(!expanded)}/>
      </div>
    </div>
    {s.error && <div className="error-note" role="alert">{s.error}<button aria-label="关闭提示" onClick={() => s.setError('')}><X/></button></div>}
    <Readout state={s.state} connected={s.connected}/>
    <canvas ref={axes} className="axes" width="188" height="188" aria-label="三维坐标轴"/>
    <div className="mouse-help"><Mouse/>左键旋转 <i/> 右键平移 <i/> 滚轮缩放</div>
  </section>
}

function Drive({ s }: { s: Station }) {
  const disabled = !s.canDrive
  const active = s.state?.skill
  const skillName = skills.find(([, action]) => action === active)?.[2] ?? emotions.get(active ?? '')
  const voice = s.voiceEvent
  const acceptedSkill = voice?.status === 'accepted' && skills.find(([, action]) => action === voice.intent)?.[2]
  const suggestion = voice?.source === 'host_voice' && voice.status === 'suggested' && !s.voiceBusy
    && !s.voiceRecording && !s.voiceStarting && !s.voiceProblem
    ? skills.find(([, action]) => action === voice.suggestion)?.[2] : undefined
  const phase = s.state?.skillPhase
  const kick = s.state?.lastKick
  const chirping = s.chirping || (s.state?.chirping && !s.state.paused)
  const soundOnly = s.target === 'sim' && (s.state?.paused || s.state?.safety.limp)
  const status = s.state?.paused ? '仿真已暂停' : s.state?.safety.limp ? '请先使能'
    : s.state?.safety.fallen ? '请先复位站立'
    : skillName ? skillName + (phase === 'prepare' ? ' · 站稳中' : phase === 'recover' ? ' · 恢复站姿' : ' · 执行中')
    : kick ? (kick.side === 'kick_left' ? '左脚' : '右脚') + '最高离地 ' + (100 * kick.height).toFixed(1) + ' cm'
    : ''
  return <>
    <section className="drive">
      <div className="section-title"><h2>移动控制</h2>
        <span className={s.armed ? 'ready' : ''}>{s.armed ? <LockKeyholeOpen/> : <LockKeyhole/>}
          {s.armed ? '已解锁' : '只读锁定'}
        </span>
      </div>
      <div className="gear-bar" aria-label="速度挡位" role="group">
        {gears.map(([id, label], i) => <button key={id} aria-pressed={s.gear === id}
          disabled={!s.live} title={'前进指令上限 ' + limits[id][0] + ' m/s'} onClick={() => s.selectGear(id)}>
          <span className={'speed-bars bars-' + i}><i/><i/><i/></span>{label}
        </button>)}
      </div>
      <div className="direction-pad" aria-label="按住移动">
        {directions.map(([key, name, Icon]) => <button key={key} disabled={disabled}
          aria-label={name + ' ' + key} aria-pressed={s.pressed.includes(key)}
          title={disabled ? '连接并解锁后可操控' : '按住' + name}
          onPointerDown={e => {
            if (e.button !== 0) return
            e.currentTarget.setPointerCapture(e.pointerId)
            s.press('pointer' + e.pointerId, key)
          }}
          onLostPointerCapture={e => s.press('pointer' + e.pointerId)}
          onPointerCancel={e => s.press('pointer' + e.pointerId)}
          onPointerUp={e => s.press('pointer' + e.pointerId)}
          onContextMenu={e => e.preventDefault()}>
          <Icon/><kbd>{key}</kbd>
        </button>)}
      </div>
      <div className="voice-control">
        <button className={'voice-button' + (s.voiceRecording ? ' listening' : '')}
          disabled={!s.live || !s.voiceStatus.available || s.voiceStarting || s.voiceBusy}
          onClick={() => s.voiceRecording ? void s.stopVoice() : void s.startVoice()}
          aria-label={s.voiceRecording ? '结束录音并识别' : s.voiceStarting ? '等待麦克风权限' : '开始语音指令'}>
          <Mic/>{s.voiceRecording ? '结束并识别' : s.voiceStarting ? '打开麦克风…' : s.voiceBusy ? '本地识别中' : s.voiceProblem ? '重试语音' : '语音指令'}
        </button>
        {s.voiceRecording && <div className="voice-meter" aria-hidden="true">
          {Array.from({ length: 15 }, (_, index) => <i key={index} style={{
            transform: 'scaleY(' + Math.max(.12, Math.min(1, s.voiceLevel * 12 * ((index % 3 + 1) / 2))) + ')',
          }}/>)}
        </div>}
        <div className="voice-result" aria-live="polite">
          {!s.voiceStatus.available
            ? <span>语音模型未就绪，运行 tools\setup_voice_model.py</span>
            : s.voiceRecording
              ? <span>正在听，最长 8 秒。再次点击结束。</span>
              : s.voiceStarting
                ? <span>请允许浏览器使用麦克风；若没有弹窗，请检查地址栏的站点权限。</span>
              : s.voiceBusy
                ? <span>正在本机离线识别…</span>
              : s.voiceProblem
                ? <span className="voice-error" role="alert">{s.voiceProblem}</span>
              : voice?.text || voice?.reason
                ? <><b>{voice.source === 'robot_voice' ? '板端语音' : '上位机语音'}</b>
                  {voice.text && <span>“{voice.text.replace(/<unk>/g, '…')}”</span>}
                  <em data-status={voice.status}>{voiceStatusLabel(voice.status)}{acceptedSkill && ' · ' + acceptedSkill}</em>
                  {voice.reason && <small>{voice.reason}</small>}</>
                : <span>试试「翻个跟头」「捡起来」「左脚踢一下」。{disabled ? '解锁后可做动作，锁定时可以说「停止」。' : ''}</span>}
        </div>
        {suggestion && <div className="voice-review" role="group" aria-label="确认语音动作">
          <div role="status">想让我{suggestion}吗？
            <small>{disabled ? '等待操控窗口确认' : <>{(voice?.review_ms ?? 10000) / 1000} 秒内确认，或重说「{voice?.example}」</>}</small>
          </div>
          {!disabled && <>
            <button onClick={() => s.reviewVoice(false)}>取消</button>
            <button className="confirm-skill" onClick={() => s.reviewVoice(true)}
              disabled={!s.state || !!active || s.state.seated || s.state.paused || s.state.safety.fallen || s.state.safety.limp}>
              <Check/>执行{suggestion}
            </button>
          </>}
        </div>}
      </div>
    </section>
    <section className="skills">
      <div className="section-title"><h2>快捷动作</h2>
        <span role="status">{chirping ? (soundOnly ? '仅播放声音' : '正在鸣叫') : s.canDrive ? status : ''}</span>
      </div>
      <div className="skill-grid">
        {skills.map(([key, action, name]) => <button key={key} disabled={disabled}
          data-active={action === 'chirp' ? chirping : active === action}
          onClick={() => s.skill(action)} title={disabled ? '连接并解锁后可操控' : name + ' · ' + key}>
          <kbd>{key}</kbd><SkillIcon skill={action}/><span>{name}</span>
        </button>)}
      </div>
    </section>
    <section className="basic">
      <div className="section-title"><h2>基础指令</h2></div>
      <div className="commands">
        <button disabled={disabled} onClick={() => s.rpc('robot.init')} title="Init · R"><RotateCcw/>初始化</button>
        <button disabled={disabled} onClick={() => s.rpc('robot.enable', { on: true })} title="Enable"><CirclePower/>使能</button>
        <button disabled={!s.live} onClick={s.stop} title="Stop"><Square/>停止</button>
        <button disabled={disabled} onClick={() => s.rpc('robot.rest')} title="Rest"><Pause/>休息</button>
      </div>
    </section>
  </>
}

function voiceStatusLabel(status?: string) {
  return ({
    listening: '聆听中', recognized: '已识别', accepted: '已接受', started: '执行中',
    completed: '已完成', refused: '未执行', unrecognized: '未识别', suggested: '待确认', cancelled: '已取消',
  } as Record<string, string>)[status ?? ''] ?? ''
}

const controls = [
  ['颈部俯仰', 80], ['头部俯仰', 80], ['左右转头', 80], ['歪头', 25],
  ['身体侧倾', 10], ['身体俯仰', 10], ['鸭嘴开合', 100],
] as const

function Expressions({ s }: { s: Station }) {
  const active = s.state?.skill
  const label = emotions.get(active ?? '')
  const disabled = !s.canDrive
  return <>
    <section>
      <div className="section-title">
        <h2>表情动作</h2>
        {label && s.canDrive
          ? <button className="subtle" onClick={s.stop}><Square/>停止{label}</button>
          : <span role="status">{disabled ? '解锁后可操控' : s.state?.paused ? '仿真已暂停'
            : s.state?.safety.limp ? '请先使能' : s.state?.seated ? '坐姿 · 按 1 站起' : '头部与鸭嘴联动'}</span>}
      </div>
      <div className="expressions">
        {Array.from(emotions, ([name, title]) =>
          <button key={name} disabled={disabled || !!active} data-active={name === active}
            onClick={() => s.skill(name)}>{title}</button>)}
      </div>
    </section>
    <section>
      <div className="section-title"><h2>姿态调节</h2>
        <button className="subtle" disabled={disabled} onClick={() => s.adjust('all')}><RotateCcw/>全部回中</button>
      </div>
      <div className="poses">
        {controls.map(([name, limit], i) => {
          const mouth = i === 6
          const scale = mouth ? 100 : 180 / Math.PI
          const value = Math.round(s.pose[i] * scale)
          const seatedBody = (i === 4 || i === 5) && s.state?.seated
          return <label key={name}>
            {name}
            <input type="range" aria-label={name} min={mouth ? 0 : -limit} max={limit} value={value}
              disabled={disabled || !!active || seatedBody}
              onChange={e => s.adjust(i, Number(e.target.value) / scale)}/>
            <output>{value}{mouth ? '%' : '°'}</output>
          </label>
        })}
      </div>
    </section>
  </>
}

function Lab({ s }: { s: Station }) {
  const sim = s.connected && s.target === 'sim'
  return <>
    <section><div className="section-title"><h2>仿真实验室</h2><span>MuJoCo</span></div>
      {!sim && <p>连接本地模拟器后可使用下方工具。</p>}
      <div className="lab-buttons">
        <button disabled={!sim} onClick={() => s.rpc('sim.reset', { keyframe: 'STAND' })}><RotateCcw/>复位站姿</button>
        <button disabled={!sim} onClick={() => s.rpc('sim.reset', { keyframe: 'SIT' })}><Undo2/>复位坐姿</button>
        <button disabled={!sim} onClick={() => s.rpc('sim.push', { vx: .5, vy: 0 })}><ArrowUp/>前向推力</button>
        <button disabled={!sim} onClick={() => s.rpc('sim.push', { vx: 0, vy: .5 })}><ArrowLeft/>侧向推力</button>
        <button disabled={!sim} onClick={() => s.rpc('sim.pause', { paused: true })}><Pause/>暂停</button>
        <button disabled={!sim} onClick={() => s.rpc('sim.pause', { paused: false })}><Play/>继续</button>
        <button disabled={!sim || !s.state?.paused} onClick={() => s.rpc('sim.step', { ticks: 1 })}><Play/>单步 20 ms</button>
      </div>
    </section>
    <section><div className="section-title"><h2>运行诊断</h2></div>
      <dl>{[
        ['仿真时间', sim && s.state ? s.state.t.toFixed(2) + ' s' : '—'],
        ['BAM 电机模型', !sim || !s.diagnostics.sim ? '—' : s.diagnostics.sim.bam_enabled ? '开启' : '关闭'],
        ['控制频率', sim ? format(s.diagnostics.loop?.hz, ' Hz') : '—'],
        ['实时率', sim ? format(s.diagnostics.sim?.rtf, ' ×', 2) : '—'],
        ['仿真电量', sim ? format(s.diagnostics.health?.battery?.percent, '%') : '—'],
      ].map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    </section>
  </>
}

function JointData({ state }: { state: RobotState | null }) {
  return <section>
    <div className="section-title"><h2>关节遥测</h2><span>rad · rad/s</span></div>
    <table><thead><tr><th>关节</th><th>角度</th><th>目标</th><th>速度</th></tr></thead>
      <tbody>{joints.map((name, i) => <tr key={name}>
        <th>{name}</th>
        <td>{state?.joints[i].toFixed(2) ?? '—'}</td>
        <td>{state?.targets[i].toFixed(2) ?? '—'}</td>
        <td>{state?.velocities[i].toFixed(2) ?? '—'}</td>
      </tr>)}</tbody>
    </table>
  </section>
}

function Replay({ s }: { s: Station }) {
  const playing = s.connected && s.target === 'replay'
  return <>
    <section>
      <div className="section-title">
        <h2>离线回放</h2>
        <button className="subtle" onClick={s.refreshRecordings}><RefreshCcw/>刷新</button>
      </div>
      <div className="file-list">
        {!s.recordings.length && <p>暂时没有录制文件。连接后点击顶部的「录制」，即可保存遥测数据。</p>}
        {s.recordings.map(item => <button key={item.name}
          aria-pressed={s.replayName === item.name} disabled={playing}
          onClick={() => s.setReplayName(item.name)}>
          <History/><span>{item.name}<small>{(item.size / 1024).toFixed(1)} KB</small></span>
          {s.replayName === item.name && <Check/>}
        </button>)}
      </div>
    </section>
    <section>
      <div className="section-title"><h2>播放速度</h2></div>
      <div className="gear-bar">
        {[.25, .5, 1, 2].map(rate => <button key={rate} disabled={playing} aria-pressed={rate === s.speed}
          onClick={() => s.setSpeed(rate)}>{rate}×</button>)}
      </div>
      <button className="play" onClick={() => playing ? s.disconnect() : s.connect('replay')}
        disabled={!s.replayName || s.busy || !s.online || s.live || s.recording}>
        {playing ? <><Square/>结束回放</> : <><Play/>播放录制</>}
      </button>
      {s.live && <p>请先断开当前连接，再播放录制。</p>}
    </section>
  </>
}

function format(value: number | undefined, unit: string, digits = 0) {
  return typeof value === 'number' ? value.toFixed(digits) + unit : '—'
}

function StatusItem({ icon: Icon, label, children }: { icon: LucideIcon; label: string; children: ReactNode }) {
  return <span><Icon/>{label}<b>{children}</b></span>
}

function StatusBar({ s }: { s: Station }) {
  const [opened, setOpened] = useState<'events' | 'keys' | null>(null)
  const diag = s.connected ? s.diagnostics : undefined
  const motors = diag?.health?.motors
  const dialog = useRef<HTMLDialogElement>(null)
  const show = (panel: 'events' | 'keys') => {
    s.clear()
    setOpened(panel)
    dialog.current?.showModal()
  }
  return <footer>
    <div className="stats">
      <StatusItem icon={Activity} label="控制频率">{format(diag?.loop?.hz, ' Hz')}</StatusItem>
      <StatusItem icon={Gauge} label="实时率">{format(diag?.sim?.rtf, '×', 2)}</StatusItem>
      <StatusItem icon={Cpu} label="舵机">{motors ? motors.online + '/' + motors.total : '—'}</StatusItem>
      <StatusItem icon={BatteryMedium} label={s.target === 'sim' ? '仿真电量' : '电量'}>{format(diag?.health?.battery?.percent, '%')}</StatusItem>
    </div>
    <button className="subtle" onClick={() => show('keys')}><Keyboard/>快捷键</button>
    <button className="subtle" onClick={() => show('events')}><ScrollText/>事件日志<ChevronUp size={14}/></button>
    <dialog ref={dialog} aria-label={opened === 'keys' ? '快捷键' : '事件日志'} onClose={() => setOpened(null)}
      onClick={event => { if (event.target === dialog.current) dialog.current.close() }}>
      <div className="sheet">
        <div className="section-title">
          <h2>{opened === 'keys' ? '快捷键' : '事件日志'}</h2>
          <button className="subtle" aria-label="关闭" onClick={() => dialog.current?.close()}><X/></button>
        </div>
        {opened === 'keys' ? <dl>{shortcuts.map(([title, keys]) => <div key={title}>
          <dt>{title}</dt><dd>{keys.split(' ').map(key => <kbd key={key}>{key}</kbd>)}</dd>
        </div>)}</dl> : <div className="logs">
          {!s.events.length && <p>暂无事件</p>}
          {s.events.map(({ time, text }, i) => <div key={i}><time>{time}</time>{text}</div>)}
        </div>}
      </div>
    </dialog>
  </footer>
}

export default function App() {
  const station = useStation()
  const [tab, setTab] = useState<Tab>('drive')
  const choose = (target: TargetMode) => {
    station.setTarget(target)
    setTab(target === 'replay' ? 'replay' : 'drive')
  }
  return <div className="app-shell">
    <Header s={station} choose={choose}/>
    <main>
      <Viewport s={station}/>
      <aside>
        <nav aria-label="控制面板">
          {tabs.map(([id, name, Icon]) => <button key={id} aria-pressed={tab === id} onClick={() => { station.clear(); setTab(id) }}>
            <Icon/>{name}
          </button>)}
        </nav>
        <div key={tab} className="panel">
          {tab === 'drive' && <Drive s={station}/>}
          {tab === 'express' && <Expressions s={station}/>}
          {tab === 'sim' && <Lab s={station}/>}
          {tab === 'data' && <JointData state={station.state}/>}
          {tab === 'replay' && <Replay s={station}/>}
        </div>
      </aside>
    </main>
    <StatusBar s={station}/>
  </div>
}
