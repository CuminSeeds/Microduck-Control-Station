export type RobotState = {
  t: number
  policy: string
  skill?: string
  skillPhase?: 'prepare' | 'active' | 'recover'
  skillElapsed?: number
  seated?: boolean
  lastKick?: { side: 'kick_left' | 'kick_right'; height: number }
  paused?: boolean
  chirping?: boolean
  joints: number[]
  targets: number[]
  velocities: number[]
  currents_ma: number[]
  safety: { fallen: boolean; gravity: number[]; gain: number; limp: boolean }
  move: { requested: number[]; applied: number[] }
  odom: { position: number[]; yaw: number }
  imu: { quat: number[]; gyro: number[]; frame?: 'world' }
}

export type TargetMode = 'sim' | 'real_ssh' | 'replay'
export type Diagnostics = {
  health?: { healthy?: boolean; battery?: { voltage?: number; percent?: number }; motors?: { online?: number; total?: number }; reason?: string; fallen?: boolean }
  sim?: { rtf?: number; timestep?: number; bam_enabled?: boolean; delay_steps?: number }
  loop?: { hz?: number; missed?: number }
  safety?: { fallen?: boolean; limp?: boolean }
  recording?: boolean
  replay?: string | null
}

export const HOME = [0, -0.087, -0.458, -0.005, 0.453, 0.349, 0.349, 0, 0, 0, 0, 0.087, 0.458, 0.005, -0.453]

function finiteArray(value: unknown, length: number, fallback: number[]): number[] {
  if (!Array.isArray(value)) return fallback.slice(0, length)
  return Array.from({ length }, (_, index) => {
    const number = Number(value[index])
    return Number.isFinite(number) ? number : (fallback[index] ?? 0)
  })
}

export function normalizeRobotState(value: unknown): RobotState | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, any>
  const safety = raw.safety && typeof raw.safety === 'object' ? raw.safety : {}
  const move = raw.move && typeof raw.move === 'object' ? raw.move : {}
  const imu = raw.imu && typeof raw.imu === 'object' ? raw.imu : {}
  const odom = raw.odom && typeof raw.odom === 'object' ? raw.odom : {}
  return {
    t: Number.isFinite(Number(raw.t)) ? Number(raw.t) : 0,
    policy: typeof raw.policy === 'string' ? raw.policy : 'unknown',
    skill: typeof raw.skill === 'string' ? raw.skill : undefined,
    skillPhase: ['prepare', 'active', 'recover'].includes(raw.skill_phase) ? raw.skill_phase : undefined,
    skillElapsed: Number.isFinite(raw.skill_elapsed) ? raw.skill_elapsed : undefined,
    seated: raw.seated === true,
    lastKick: ['kick_left', 'kick_right'].includes(raw.last_kick?.skill) && Number.isFinite(raw.last_kick?.height_m)
      ? { side: raw.last_kick.skill, height: raw.last_kick.height_m } : undefined,
    paused: raw.paused === true,
    chirping: raw.chirping === true,
    joints: finiteArray(raw.joints, 15, HOME),
    targets: finiteArray(raw.targets, 15, HOME),
    velocities: finiteArray(raw.velocities, 15, new Array(15).fill(0)),
    currents_ma: finiteArray(raw.currents_ma, 15, new Array(15).fill(0)),
    safety: { fallen: Boolean(safety.fallen), gravity: finiteArray(safety.gravity, 3, [0, 0, -1]), gain: Number(safety.gain) || 0, limp: Boolean(safety.limp) },
    move: { requested: finiteArray(move.requested, 3, [0, 0, 0]), applied: finiteArray(move.applied, 3, [0, 0, 0]) },
    odom: { position: finiteArray(odom.position, 3, [0, 0, 0.12]), yaw: Number.isFinite(Number(odom.yaw)) ? Number(odom.yaw) : 0 },
    imu: { quat: finiteArray(imu.quat, 4, [1, 0, 0, 0]), gyro: finiteArray(imu.gyro, 3, [0, 0, 0]),
      frame: imu.frame === 'world' ? 'world' : undefined },
  }
}
