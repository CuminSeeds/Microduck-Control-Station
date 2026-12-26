export const skills = [
  ['1', 'sit_toggle', '坐 / 站'],
  ['2', 'ground_pick', '啄取'],
  ['3', 'kick_left', '左踢'],
  ['4', 'kick_right', '右踢'],
  ['5', 'roulade', '前滚翻'],
  ['G', 'chirp', '鸣叫'],
] as const

type Skill = typeof skills[number][1]

// Tiny side views of the single-lens Microduck, drawn in the same
// coordinate system so the shell, hinge and bill line up in each pose.
function Head({ talking = false }) {
  return <g>
    <path fill="#fff8e8" d="M-16 3Q-16-10-5-11H4Q16-11 16 3Z"/>
    <path fill="#a5a39e" d="M-6 3Q-5-10 5-10Q15-10 16 3Z"/>
    <path d="M-15 1L-7 2V4H-15Z" fill="#dfd7c8" stroke="none"/>
    <path fill="#ff941a" d="M-16 2H16Q18 2 17 5H-16Z"/>
    <path fill="#ffb733" transform={talking ? 'rotate(18 -13 4)' : undefined}
      d="M-14-1Q-14-3-11-2L-10 5H16Q17 8 14 8H-12L-14 6Z"/>
    <circle cx="5" cy="-3" r="5.2" fill="#ffb21e"/>
    <circle cx="5" cy="-3" r="3.1" fill="#262626" stroke="none"/>
    <circle cx="6" cy="-4" r="1.1" fill="white" stroke="none"/>
    <path d="M11-2h1.6"/>
  </g>
}

function Body() {
  return <g>
    <path fill="#67635e" d="M-6-6L2-13L6-10L1-4L1 4H-6Z"/>
    <path fill="#fff9e9" d="M-9-6Q-4-8 6-5L8 4Q4 8-7 6L-10 2Z"/>
    <path fill="#d5cfc0" d="M-9-5L-6-3L-5 6L-9 3Z"/>
    <path d="M-1-2L3-1M-1 1L3 2" strokeWidth="1.3"/>
  </g>
}

function Leg({ bent = false }) {
  return <g>
    <path d={bent ? 'M0 0L6 4L-2 8' : 'M0 0L3 6L0 13'} strokeWidth="5"/>
    <circle cx={bent ? 6 : 3} cy={bent ? 4 : 6} r="1.2" fill="#c9c4b9" stroke="none"/>
    <path transform={bent ? 'translate(-2 8)' : 'translate(0 13)'} fill="#ffad1a"
      d="M-3 0H6L9 3Q9 5 7 5H-3Q-5 5-4 2Z"/>
  </g>
}

export function SkillIcon({ skill }: { skill: Skill }) {
  const kick = skill === 'kick_left' || skill === 'kick_right'
  const sit = skill === 'sit_toggle'
  const roll = skill === 'roulade'
  const pick = skill === 'ground_pick'
  const chirp = skill === 'chirp'
  return <svg viewBox="0 0 82 66" fill="none" stroke="#2d2c29" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <ellipse cx="40" cy="60" rx="24" ry="2.5" fill="#e2ded5" stroke="none"/>
    <g transform={skill === 'kick_left' ? 'translate(82 0) scale(-1 1)' : undefined}>
      {roll ? <>
        <g transform="translate(43 33) rotate(125) scale(.83)">
          <g transform="translate(-3 6) rotate(-18)"><Leg bent/></g>
          <Body/>
          <g transform="translate(9 -16) rotate(24)"><Head/></g>
        </g>
        <path stroke="#e27d06" strokeWidth="2.6" d="M15 43A27 27 0 0 1 60 15M59 7L61 16L52 16"/>
        <path d="M65 40Q64 48 57 52M70 44L68 49"/>
      </> : pick ? <>
        <g transform="translate(23 35) rotate(30)"><Body/></g>
        <g transform="translate(19 41)"><Leg/></g>
        <g transform="translate(31 41)"><Leg/></g>
        <g transform="translate(49 40) rotate(51)"><Head/></g>
        <path stroke="#e27d06" d="M54 19L60 12M59 24L68 20"/>
        <circle cx="60" cy="58" r="2" stroke="none" fill="#e27d06"/>
      </> : <>
        <g transform={sit ? 'translate(31 41)' : kick ? 'translate(30 35) rotate(-12)' : 'translate(33 35)'}>
          <g transform="translate(-7 6)"><Leg bent={sit}/></g>
          <Body/>
          <g transform={kick ? 'translate(6 6) rotate(-68)' : 'translate(5 6)'}><Leg bent={sit}/></g>
          <g transform={chirp ? 'translate(6 -19) rotate(-15)' : 'translate(6 -18)'}><Head talking={chirp}/></g>
        </g>
        {sit && <path stroke="#e27d06" strokeWidth="2.6" d="M63 19V43M58 24L63 18L68 24M58 38L63 44L68 38"/>}
        {kick && <>
          <circle cx="64" cy="32" r="6.6" fill="white"/>
          <path d="M65 29L68 32L65 35L61 33L62 30Z" fill="#46433f" strokeWidth=".8"/>
          <path stroke="#e27d06" d="M54 28L50 25M58 23L57 18M56 46L62 44"/>
        </>}
        {chirp && <path stroke="#e27d06" strokeWidth="2.6" d="M62 15L68 10M63 21L72 20M62 27L69 31"/>}
      </>}
    </g>
  </svg>
}
