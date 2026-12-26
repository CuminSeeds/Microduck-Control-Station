import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { Grid, OrbitControls, useGLTF } from '@react-three/drei'
import { Component, memo, Suspense, useEffect, useMemo, useRef, type ComponentRef, type ReactNode, type RefObject } from 'react'
import * as THREE from 'three'
import { HOME, type RobotState } from './telemetry'

const asset = '/assets/studio_3d/microduck_visual.glb'
const zAxis = new THREE.Vector3(0, 0, 1)
const jointNames = [
  'yaw2roll', 'hip_l', 'upper_leg_left', 'leg_left', 'ankle_left',
  'cable_guide', 'neck_pitch', 'yaw_bearing_surface', 'bottom_head_shell', 'jaw',
  'yaw2roll_2', 'hip_l_2', 'upper_leg_right', 'leg_right', 'ankle_right',
]
export type ViewMode = 'free' | 'follow' | 'orbit'
type Feed = RefObject<RobotState>
type CameraProps = { feed: Feed; mode: ViewMode; reset: number }
type SceneProps = CameraProps & { grid: boolean; ghost: boolean; axes: RefObject<HTMLCanvasElement> }

class SceneBoundary extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: '' }
  static getDerivedStateFromError(error: unknown) {
    return { error: error instanceof Error ? error.message : String(error) }
  }
  render() {
    if (!this.state.error) return this.props.children
    return <div className="scene-error">
      <img src="/assets/brand/microduck.webp" alt="" width="86"/>
      <strong>三维场景无法加载</strong>
      <span>{this.state.error}</span>
      <button onClick={() => { useGLTF.clear(asset); this.setState({ error: '' }) }}>重新加载</button>
    </div>
  }
}

// Local studio lighting, with the shell, servos and beak identified by MJCF
// material. Only clone materials, so the two poses share the heavy CAD meshes.
function finish(name: string) {
  if (/^(top_head_shell|left_shell|right_shell|upper_leg_(left|right))/.test(name)) return '#fff6e2'
  if (/^face_part/.test(name)) return '#888884'
  if (/^eye|^sole|^soft_mouth|^jaw_soft/.test(name)) return '#ffb21c'
  if (/^bottom_head_shell|^foot|^jaw|^ankle/.test(name)) return '#ff790e'
  if (/^xl330|^prt0001|^flash_lens|^cable_guide/.test(name)) return '#34363a'
  if (/^hip|^leg|^neck|plate|support/.test(name)) return '#d7cdbc'
  if (/bearing|^yaw_roll_motion/.test(name)) return '#a2a6a7'
  return '#54565a'
}

// The CAD eye is a hollow camera mount. The lens sits just inside its rim.
function addLens(eye: THREE.Mesh) {
  const lens = new THREE.Group()
  lens.position.x = -0.004
  lens.rotation.y = -Math.PI / 2
  const layers: [number, number, string, number?, number?][] = [
    [0.0108, 0, '#28272b'], [0.0085, 0.0002, '#545461'], [0.007, 0.0004, '#121821'],
    [0.0021, 0.0006, '#ffffff', 0.0032, -0.0034], [0.00095, 0.0007, '#c4d4e0', 0.0003, -0.0056],
  ]
  for (const [r, depth, color, x = 0, y = 0] of layers) {
    const disc = new THREE.Mesh(new THREE.CircleGeometry(r, 48), new THREE.MeshBasicMaterial({ color }))
    disc.position.set(x, y, depth)
    lens.add(disc)
  }
  eye.add(lens)
}

function Duck({ feed, target = false }: { feed: Feed; target?: boolean }) {
  const { scene } = useGLTF(asset)
  const root = useRef<THREE.Group>(null)
  const assembly = useMemo(() => {
    const model = scene.clone(true)
    const materials = new Map<string, THREE.Material>()
    const eyes: THREE.Mesh[] = []
    model.traverse(part => {
      if (!(part instanceof THREE.Mesh)) return
      part.castShadow = !target
      part.receiveShadow = !target
      const name = part.material.name
      if (!materials.has(name)) {
        materials.set(name, target
          ? new THREE.MeshBasicMaterial({ color: '#00a3ab', transparent: true, opacity: 0.28, depthWrite: false })
          : new THREE.MeshStandardMaterial({ color: finish(name), roughness: 0.63, metalness: 0.035 }))
      }
      part.material = materials.get(name)!
      if (!target && name.startsWith('eye_')) eyes.push(part)
    })
    eyes.forEach(addLens)
    const joints = jointNames.map(name => {
      const node = model.getObjectByName(name)!
      return { node, base: node.quaternion.clone() }
    })
    const trunk = model.getObjectByName('trunk_base')!
    // Pivot at the trunk rather than rotating around the floor.
    trunk.position.set(0, 0, 0)
    return { model, joints, materials, eyes, current: [...HOME], rotation: new THREE.Quaternion() }
  }, [scene, target])
  useEffect(() => () => {
    assembly.materials.forEach(material => material.dispose())
    assembly.eyes.forEach(eye => eye.children.forEach(child => child.traverse(mesh => {
      if (mesh instanceof THREE.Mesh) { mesh.geometry.dispose(); mesh.material.dispose() }
    })))
  }, [assembly])
  useFrame((_, dt) => {
    const group = root.current
    if (!group) return
    const state = feed.current
    const pose = (target ? state?.targets : state?.joints) ?? HOME
    const kicking = state?.policy === 'kick_left' || state?.policy === 'kick_right'
    const rolling = state?.policy === 'roulade'
    const { joints, current, rotation } = assembly
    joints.forEach(({ node, base }, i) => {
      const fastJoint = rolling || jointNames[i] === 'jaw' || (kicking && (i < 5 || i >= 10))
      current[i] = THREE.MathUtils.damp(current[i], pose[i], fastJoint ? 65 : 15, dt)
      node.quaternion.copy(base).multiply(rotation.setFromAxisAngle(zAxis, current[i] - HOME[i]))
    })
    const p = state?.odom.position
    group.position.set(p?.[0] ?? 0, p?.[1] ?? 0, p?.[2] ?? 0.117)
    if (state?.imu.frame === 'world') {
      // MuJoCo sends a world-space quaternion in w,x,y,z order. In a roll
      // yaw and pitch alone become ambiguous as the trunk passes vertical.
      const [w, x, y, z] = state.imu.quat
      group.quaternion.set(x, y, z, w).normalize()
    } else {
      const gravity = state?.safety.gravity ?? [0, 0, -1]
      group.rotation.set(Math.atan2(-gravity[1], -gravity[2]), Math.asin(THREE.MathUtils.clamp(gravity[0], -1, 1)), state?.odom.yaw ?? 0, 'ZYX')
    }
  })
  return <group ref={root}><primitive object={assembly.model}/></group>
}

useGLTF.preload(asset)

function floorTexture() {
  const c = document.createElement('canvas')
  c.width = c.height = 1024
  const ctx = c.getContext('2d')!
  ctx.translate(512, 512)
  // A soft contact patch under the stance plus a heading mark on the scale.
  const shade = ctx.createRadialGradient(0, 0, 0, 0, 0, 330)
  shade.addColorStop(0, 'rgba(74,57,32,.19)')
  shade.addColorStop(0.65, 'rgba(74,57,32,.065)')
  shade.addColorStop(1, 'rgba(74,57,32,0)')
  ctx.fillStyle = shade
  ctx.fillRect(-330, -330, 660, 660)
  ctx.strokeStyle = 'rgba(183,121,32,.55)'
  ctx.lineWidth = 2.7
  ctx.beginPath()
  ctx.arc(0, 0, 416, .06, Math.PI * 2 - .06)
  ctx.stroke()
  for (let i = 1; i < 72; i++) {
    ctx.rotate(Math.PI / 36)
    ctx.beginPath()
    ctx.moveTo(415, 0)
    ctx.lineTo(i % 9 === 0 ? 388 : 406, 0)
    ctx.stroke()
  }
  ctx.rotate(Math.PI / 36)
  ctx.fillStyle = '#f28b08'
  ctx.beginPath()
  ctx.moveTo(453, 0); ctx.lineTo(396, -23); ctx.lineTo(405, 0); ctx.lineTo(396, 23)
  ctx.fill()
  const texture = new THREE.CanvasTexture(c)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.anisotropy = 4
  return texture
}

function Floor({ feed, grid }: Pick<SceneProps, 'feed' | 'grid'>) {
  const marker = useRef<THREE.Mesh>(null)
  const light = useRef<THREE.DirectionalLight>(null)
  const aim = useMemo(() => new THREE.Object3D(), [])
  const texture = useMemo(floorTexture, [])
  useEffect(() => () => texture.dispose(), [texture])
  useFrame(() => {
    const odom = feed.current?.odom
    const x = odom?.position[0] ?? 0
    const y = odom?.position[1] ?? 0
    marker.current!.position.set(x, y, -0.0002)
    marker.current!.rotation.z = odom?.yaw ?? 0
    aim.position.set(x, y, .12)
    light.current!.position.set(x + .48, y - .29, 1.25)
  })
  return <>
    <hemisphereLight args={['#fffcf6', '#d3cfc9', 1.75]} position={[0, 0, 1]}/>
    <directionalLight position={[-2, 1, 2]} intensity={1.65} color="#fff7eb"/>
    <primitive object={aim}/>
    <directionalLight ref={light} target={aim} castShadow intensity={1.94} shadow-mapSize={[1024, 1024]}
      shadow-camera-left={-.37} shadow-camera-right={.37} shadow-camera-top={.37} shadow-camera-bottom={-.37}
      shadow-camera-near={.1} shadow-camera-far={3} shadow-normalBias={.0009} shadow-bias={-.0001} shadow-radius={5}/>
    <mesh position={[0, 0, -.0007]} receiveShadow>
      <planeGeometry args={[200, 200]}/><shadowMaterial transparent color="#4d4336" opacity={.18} depthWrite={false}/>
    </mesh>
    {grid && <Grid rotation={[Math.PI / 2, 0, 0]} side={THREE.DoubleSide} followCamera infiniteGrid
      args={[10, 10]} cellSize={.05} sectionSize={.25} cellThickness={.72} sectionThickness={.95}
      cellColor="#c1bdb3" sectionColor="#d0ccc2" fadeDistance={2.15} fadeStrength={1.6}/>}
    <mesh ref={marker} renderOrder={2}>
      <planeGeometry args={[.369, .369]}/><meshBasicMaterial map={texture} transparent depthWrite={false}/>
    </mesh>
  </>
}

function CameraRig({ feed, mode, reset }: CameraProps) {
  const controls = useRef<ComponentRef<typeof OrbitControls>>(null)
  const camera = useThree(s => s.camera)
  const previous = useRef({ mode, reset: -1, x: 0, y: 0 })
  useFrame(() => {
    const orbit = controls.current
    if (!orbit) return
    const last = previous.current
    const odom = feed.current?.odom
    const x = odom?.position[0] ?? 0
    const y = odom?.position[1] ?? 0
    if (reset !== last.reset || (mode === 'follow' && last.mode !== mode)) {
      orbit.target.set(x, y, .132)
      if (mode === 'follow') camera.position.set(-.63, -.38, .29).applyAxisAngle(zAxis, odom?.yaw ?? 0)
      else camera.position.set(.49, -.37, .185)
      camera.position.add(orbit.target)
    } else if (mode !== 'free') {
      // Translate both endpoints, preserving manual pan, rotation and zoom.
      const dx = mode === last.mode ? x - last.x : x - orbit.target.x
      const dy = mode === last.mode ? y - last.y : y - orbit.target.y
      camera.position.x += dx
      camera.position.y += dy
      orbit.target.x += dx
      orbit.target.y += dy
    }
    last.x = x; last.y = y; last.reset = reset; last.mode = mode
  }, -2) // Drei applies damping once at priority -1.
  return <OrbitControls ref={controls} makeDefault enableDamping dampingFactor={.12}
    autoRotate={mode === 'orbit'} autoRotateSpeed={1.35} maxPolarAngle={Math.PI * .495}
    rotateSpeed={.8} panSpeed={.8} zoomSpeed={.9} minDistance={.22} maxDistance={4} screenSpacePanning/>
}

// Draw the coordinate triad only when the camera orientation changes.
function Axes({ canvas }: { canvas: RefObject<HTMLCanvasElement> }) {
  const last = useMemo(() => new THREE.Quaternion(0, 0, 0, 0), [])
  useFrame(({ camera }) => {
    if (last.equals(camera.quaternion)) return
    const ctx = canvas.current?.getContext('2d')
    if (!ctx) return
    last.copy(camera.quaternion)
    ctx.setTransform(2, 0, 0, 2, 94, 94)
    ctx.clearRect(-47, -47, 94, 94)
    ctx.font = 'bold 11px Arial'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const m = camera.matrixWorld.elements
    for (const i of [0, 1, 2].sort((a, b) => m[8+a] - m[8+b])) {
      const x = m[i] * 32, y = -m[4+i] * 32
      ctx.lineWidth = 2
      ctx.fillStyle = ctx.strokeStyle = ['#df5947', '#339771', '#5487cb'][i]
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(x, y); ctx.stroke()
      ctx.beginPath(); ctx.arc(x, y, 9, 0, 2 * Math.PI); ctx.fill()
      ctx.fillStyle = '#fff'; ctx.fillText('XYZ'[i], x, y + .5)
    }
    ctx.fillStyle = '#585751'
    ctx.beginPath(); ctx.arc(0, 0, 3, 0, 2 * Math.PI); ctx.fill()
  })
  return null
}

export const Scene = memo(function Scene({ feed, grid, ghost, mode, reset, axes }: SceneProps) {
  return <SceneBoundary>
    <Canvas flat shadows="soft" dpr={[1, 1.6]} camera={{ position: [.49, -.37, .317], up: [0, 0, 1], near: .005, far: 120, fov: 40 }}>
      <Floor feed={feed} grid={grid}/>
      <Suspense fallback={null}>
        <Duck feed={feed}/>
        {ghost && <Duck feed={feed} target/>}
      </Suspense>
      <CameraRig feed={feed} mode={mode} reset={reset}/>
      <Axes canvas={axes}/>
    </Canvas>
  </SceneBoundary>
})
