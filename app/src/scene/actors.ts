/**
 * Actors — the moving population, drawn as composed parts in instanced pools.
 *
 * Nothing here decides where anything is: positions come from the fold plus the
 * interpolation of a move that an event created. The scene's whole job is to draw what
 * `WorldState` already says.
 *
 * **Families are assembled from parts.** A forklift and a reach truck differ by vertical
 * reach, and an order picker lifts its *operator* — those are the tells that make the
 * storage aisles readable, and one box per actor shows none of them. So a lift
 * truck is chassis + mast + forks + rider, each part in its own `InstancedMesh`.
 *
 * All warehouse equipment shares the OP-24 geometry. Actor kind still determines
 * whether the operator platform rises with the forks.
 *
 * The per-frame cost is one draw call per part and one matrix write per part per actor:
 * every part of an actor shares its transform, so part offsets are baked into the geometry
 * at build time. Lifting parts reuse that matrix with the mast height added in world Y,
 * which is unaffected by heading.
 */

import * as THREE from 'three'

import { positionAt } from '../runtime/motion'
import { motionPhase } from './presentation'
import { displayPos } from '../runtime/reduce'
import { robotStateAt } from '../runtime/robot'
import type { Actor, ActorKind, MasterData, RobotTop, Vec3, WorldState } from '../contracts/replay'
import { AMR_WHEELS, PICKER_WHEELS, type ActorModels, type ModelPart } from './models'
import { KINGPIN_FROM_REAR_M, RIG_DOCK_GAP, RIG_LENGTH_M, STEER_FROM_KINGPIN_M, rigPose } from './rig'
import { robotStateColor, serviceColor, type Palette } from './palette'
import { actorVisibleInScene, importedOperatorMarkerScale } from './scale'
import { CART_HANDLE_OFFSET, CART_LOAD_SCALE, CART_LOAD_SLOTS, pickCartGeometry } from './pick-cart'


/**
 * Articulated rig, anchored at the trailer's rear doors so it backs flush onto a dock: the
 * loaded semi (`scene/models.ts`) is centred on its own length, so it is pushed forward by
 * half of it plus the gap a trailer stops short of the wall.
 */
const RIG_OFFSET: [number, number, number] = [0, 0, RIG_DOCK_GAP + RIG_LENGTH_M / 2]
/** The kingpin from the actor's anchor, and the tractor's geometry moved to hinge there. */
const KINGPIN_M = RIG_DOCK_GAP + KINGPIN_FROM_REAR_M
const TRACTOR_OFFSET: [number, number, number] = [0, 0, RIG_OFFSET[2] - KINGPIN_M]

// OP-24 fork faces, operator platform and inner mast top in replay coordinates.
const FORK_Z = 1.62
const FORK_Y = 0.315
const RIDER_OFFSET: [number, number, number] = [0, 0.59, 0.34]
const MAST_TOP = 3.57

// Shoulder and hip joints in the supplied worker rig, in glTF axes.
const LIMB_PIVOT = {
  leftLeg: [0.105, 0.95, -0.016], rightLeg: [-0.105, 0.95, -0.016],
  leftArm: [0.203, 1.452, -0.005], rightArm: [-0.203, 1.452, -0.005],
} as const

/** The shipping carton as it is drawn on a belt, a lane or a bench: length, height and depth in metres. */
const CARTON_BOX: [number, number, number] = [0.5, 0.42, 0.42]

/**
 * Where a robot's containers ride, in the model's frame (`scripts/build-amr-model.py`): the
 * tray holds one, centred behind the mast on its floor; the array holds two a level on two
 * levels. Each slot also says how big the tote is drawn there, as a scale of the tote
 * primitive, because a robot's containers are smaller than a picker's cart tote. A slot index
 * past the carrier's count wraps, so a mis-sized job still draws on the robot rather than off it.
 */
const ROBOT_SLOTS: Record<RobotTop, { at: [number, number, number]; scale: [number, number, number] }[]> = {
  tray: [{ at: [0, 0.461, -0.13], scale: [0.7, 0.55, 0.7] }],
  array: [
    { at: [-0.125, 0.462, -0.155], scale: [0.36, 0.5, 0.45] },
    { at: [0.125, 0.462, -0.155], scale: [0.36, 0.5, 0.45] },
    { at: [-0.125, 0.792, -0.155], scale: [0.36, 0.5, 0.45] },
    { at: [0.125, 0.792, -0.155], scale: [0.36, 0.5, 0.45] },
  ],
}

/**
 * Per-family capacity. Sized above the busiest moment of the day: unit loads on the floor
 * at once, plus the workforce and its equipment. Freight retires when it stops being a
 * unit load — a tote at PACK_COMPLETE, a pallet at PUTAWAY_CONFIRM — so these are
 * concurrency limits, not population counts.
 */
const CAPACITY = {
  worker: 24,
  leftLeg: 24, rightLeg: 24, leftArm: 24, rightArm: 24,
  operatorMarker: 120,
  operator: 96,
  leftWheel: 96, rightWheel: 96,
  frontLeftRoller: 96, frontRightRoller: 96,
  rearLeftRoller: 96, rearRightRoller: 96,
  chassis: 96,
  carriage: 96,
  mast: 96,
  forks: 96,
  case: 300,
  tote: 240,
  // A pallet takes cartons to its cube or weight and every one stands on it until it is
  // wrapped: ten sort-lane spots building at once are over five hundred.
  carton: 900,
  pallet: 360,
  palletLoad: 360,
  tractor: 40,
  trailer: 40,
  amrChassis: 40,
  amrScreen: 40,
  amrLight: 40,
  amrLeftWheel: 40,
  amrRightWheel: 40,
  amrTray: 40,
  amrArray: 40,
  pickCart: 8,
} as const

type PoolName = keyof typeof CAPACITY
type Capacity = Record<PoolName, number>

function capacitiesFor(master?: MasterData): Capacity {
  const capacity: Capacity = { ...CAPACITY }
  if (!master) return capacity
  const resources = Object.values(master.resources)
  const pickCarts = resources.filter(resource => resource.equipment === 'PICK_CART').length
  const people = resources.filter((resource) => !resource.equipment).length + pickCarts
  const equipment = resources.length - people
  capacity.worker = Math.max(capacity.worker, people + 8)
  capacity.pickCart = Math.max(capacity.pickCart, pickCarts + 8)
  for (const name of ['leftLeg', 'rightLeg', 'leftArm', 'rightArm'] as PoolName[]) capacity[name] = capacity.worker
  capacity.operatorMarker = Math.max(capacity.operatorMarker, resources.length + 8)
  for (const name of [
    'operator', 'chassis', 'carriage', 'mast', 'forks', ...PICKER_WHEELS,
  ] as const) {
    capacity[name] = Math.max(capacity[name], equipment + 8)
  }
  const robots = resources.filter((resource) => resource.equipment === 'AMR').length
  for (const name of ['amrChassis', 'amrScreen', 'amrLight', 'amrLeftWheel', 'amrRightWheel', 'amrTray', 'amrArray'] as const) {
    capacity[name] = Math.max(capacity[name], robots + 8)
  }
  return capacity
}

type Family = 'person' | 'equipment' | 'robot' | 'tote' | 'case' | 'carton' | 'pallet' | 'truck'

const FAMILY_OF: Record<ActorKind, Family> = {
  WORKER: 'person',
  PICK_CART: 'person',
  ORDER_PICKER: 'equipment',
  FORKLIFT: 'equipment',
  PALLET_JACK: 'equipment',
  REACH_TRUCK: 'equipment',
  DOUBLE_FORKLIFT: 'equipment',
  TOTE: 'tote',
  CASE: 'case',
  CARTON: 'carton',
  PALLET: 'pallet',
  TRUCK: 'truck',
  AMR: 'robot',
}

interface Pool {
  mesh: THREE.InstancedMesh
  ids: (string | undefined)[]
  used: number
  /** Primitives are tinted from the palette; loaded models keep their own materials. */
  tinted: boolean
}

export interface ActorParts {
  group: THREE.Group
  /** Meshes the raycaster tests — bodies and loads, the things worth clicking. */
  pickTargets: THREE.InstancedMesh[]
  renderedFleet: () => Record<string,number[][]>
  visiblePickCarts: () => number
  visibleTruckRigs: () => number
  update: (world: WorldState, palette: Palette, selectedId: string | null) => void
  actorAt: (mesh: THREE.InstancedMesh, instanceId: number) => string | undefined
  retint: (palette: Palette) => void
  dispose: () => void
}

const DUMMY = new THREE.Object3D()
const COLOR = new THREE.Color()

function newPool(mesh: THREE.InstancedMesh, capacity: number, tinted: boolean): Pool {
  mesh.frustumCulled = false
  mesh.count = 0
  return { mesh, ids: new Array(capacity).fill(undefined), used: 0, tinted }
}

/** One pool of primitives, tinted from the palette each frame. */
function primitive(name: PoolName, geometry: THREE.BufferGeometry, capacities: Capacity): Pool[] {
  const material = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.75,
    metalness: 0.05,
  })
  const capacity = capacities[name]
  return [newPool(new THREE.InstancedMesh(geometry, material, capacity), capacity, true)]
}

/**
 * Pools for a loaded model: one per (geometry, material) pair it flattened to.
 *
 * `offset` shifts a copy of the geometry, which is how one worker model serves as both a
 * person on foot and a rider on a lift truck without loading it twice.
 */
function fromModel(
  parts: ModelPart[], name: PoolName, capacities: Capacity, offset?: [number, number, number],
  /** Tint each instance (`put`'s colour). For model parts that export white, such as a status light. */
  tinted = false,
): Pool[] {
  const capacity = capacities[name]
  return parts.map((part) => {
    const geometry = offset
      ? part.geometry.clone().translate(offset[0], offset[1], offset[2])
      : part.geometry
    return newPool(new THREE.InstancedMesh(geometry, part.material, capacity), capacity, tinted)
  })
}

export function buildActors(
  palette: Palette,
  models: ActorModels,
  master?: MasterData,
  activeWorkOnly = false,
  /** Metres of mast travel per rack level: the bundle's `meta.params.mast.levelHeightM`. */
  liftPerLevel = 2.4,
  toteModels?: ReadonlyMap<string, () => THREE.BufferGeometry>,
): ActorParts {
  const group = new THREE.Group()
  const capacities = capacitiesFor(master)
  const markerScale = importedOperatorMarkerScale(master?.facility.size ?? [180, 12, 90])

  // Part offsets are baked into the geometry so every part of an actor shares one matrix.
  // Local +z is the direction the actor faces.
  const worker = Object.values(models.worker).flat()
  const picker = models.orderPicker
  const wheelBounds = new THREE.Box3()
  const pickerWheels = PICKER_WHEELS.map((name) => {
    wheelBounds.makeEmpty()
    for (const { geometry } of picker[name]) {
      geometry.computeBoundingBox()
      if (geometry.boundingBox) wheelBounds.union(geometry.boundingBox)
    }
    const center = wheelBounds.getCenter(new THREE.Vector3())
    return { name, center, radius: (wheelBounds.max.y - wheelBounds.min.y) / 2 }
  })
  const robot = models.amr
  const robotWheels = robot ? AMR_WHEELS.map((name) => {
    wheelBounds.makeEmpty()
    for (const { geometry } of robot[name]) {
      geometry.computeBoundingBox()
      if (geometry.boundingBox) wheelBounds.union(geometry.boundingBox)
    }
    const center = wheelBounds.getCenter(new THREE.Vector3())
    const pool = name === 'leftWheel' ? 'amrLeftWheel' : 'amrRightWheel'
    return { pool, center, radius: (wheelBounds.max.y - wheelBounds.min.y) / 2 } as const
  }) : []
  const pools: Record<PoolName, Pool[]> = {
    worker: fromModel(models.worker.body, 'worker', capacities),
    leftLeg: fromModel(models.worker.leftLeg, 'leftLeg', capacities),
    rightLeg: fromModel(models.worker.rightLeg, 'rightLeg', capacities),
    leftArm: fromModel(models.worker.leftArm, 'leftArm', capacities),
    rightArm: fromModel(models.worker.rightArm, 'rightArm', capacities),
    operatorMarker: primitive(
      'operatorMarker',
      new THREE.SphereGeometry(0.42, 10, 8).translate(0, 3.8, 0),
      capacities,
    ),
    operator: fromModel(worker, 'operator', capacities, RIDER_OFFSET),
    chassis: fromModel(picker.chassis, 'chassis', capacities),
    mast: fromModel(picker.mast, 'mast', capacities),
    carriage: fromModel(picker.carriage, 'carriage', capacities),
    forks: fromModel(picker.forks, 'forks', capacities),
    leftWheel: fromModel(picker.leftWheel, 'leftWheel', capacities),
    rightWheel: fromModel(picker.rightWheel, 'rightWheel', capacities),
    frontLeftRoller: fromModel(picker.frontLeftRoller, 'frontLeftRoller', capacities),
    frontRightRoller: fromModel(picker.frontRightRoller, 'frontRightRoller', capacities),
    rearLeftRoller: fromModel(picker.rearLeftRoller, 'rearLeftRoller', capacities),
    rearRightRoller: fromModel(picker.rearRightRoller, 'rearRightRoller', capacities),
    case: primitive('case', new THREE.BoxGeometry(0.42, 0.34, 0.32).translate(0, 0.17, 0), capacities),
    // Freight sits *on* its position, so each box is lifted by half its own height and no
    // more. These carried a metre of conveyor height baked in, from when a carton's only
    // life was riding a belt. Once freight started being placed deliberately — on a
    // bench, in a stack on a pallet stand, on a machine's deck — that hidden offset put
    // every box a metre above wherever it was told to be. The floating palletization and
    // the tote apparently hovering at the pack bench were the same constant, twice.
    tote: primitive('tote', new THREE.BoxGeometry(0.62, 0.36, 0.46).translate(0, 0.18, 0), capacities),
    carton: primitive('carton', new THREE.BoxGeometry(...CARTON_BOX).translate(0, CARTON_BOX[1] / 2, 0), capacities),
    pallet: fromModel(models.pallet, 'pallet', capacities),
    // The load on the pallet stays a primitive: it carries the service colour.
    palletLoad: primitive(
      'palletLoad',
      new THREE.BoxGeometry(1.0, 0.75, 0.85).translate(0, 0.55, 0), capacities,
    ),
    trailer: fromModel(models.trailer, 'trailer', capacities, RIG_OFFSET),
    tractor: fromModel(models.tractor, 'tractor', capacities, TRACTOR_OFFSET),
    amrChassis: fromModel(robot?.chassis ?? [], 'amrChassis', capacities),
    amrScreen: fromModel(robot?.screen ?? [], 'amrScreen', capacities, undefined, true),
    amrLight: fromModel(robot?.light ?? [], 'amrLight', capacities, undefined, true),
    amrLeftWheel: fromModel(robot?.leftWheel ?? [], 'amrLeftWheel', capacities),
    amrRightWheel: fromModel(robot?.rightWheel ?? [], 'amrRightWheel', capacities),
    amrTray: fromModel(robot?.tray ?? [], 'amrTray', capacities),
    amrArray: fromModel(robot?.array ?? [], 'amrArray', capacities),
    pickCart: primitive('pickCart', pickCartGeometry(), capacities),
  }

  const bankTotes = new Map<string, Pool[]>()
  for (const [id, create] of toteModels ?? []) bankTotes.set(id, primitive('tote', create(), capacities))
  const families = [...Object.values(pools), ...bankTotes.values()]
  for (const family of families) {
    for (const pool of family) group.add(pool.mesh)
  }

  const paint = pools.tractor
    .map((pool) => pool.mesh.material as THREE.MeshStandardMaterial)
    .filter((material) => material.name === 'Truck cab paint')
  const livery = (next: Palette) => {
    for (const material of paint) material.color.setHex(next['truck-cab'])
  }
  livery(palette)

  const selectionRing = new THREE.Mesh(
    new THREE.TorusGeometry(1.3, 0.09, 8, 24),
    new THREE.MeshBasicMaterial({ color: palette.selected }),
  )
  selectionRing.rotation.x = -Math.PI / 2
  selectionRing.visible = false
  group.add(selectionRing)

  /** Write one instance of every pool in a family, using the transform in DUMMY. */
  const put = (family: Pool[], id: string, colour: number): void => {
    for (const pool of family) {
      if (pool.used >= pool.ids.length) continue
      const index = pool.used
      pool.used += 1
      pool.ids[index] = id
      pool.mesh.setMatrixAt(index, DUMMY.matrix)
      if (pool.tinted) {
        COLOR.setHex(colour)
        pool.mesh.setColorAt(index, COLOR)
      }
    }
  }

  /**
   * Follow a carried actor up to whatever is actually moving, or HIDDEN if anything in
   * the chain has left the floor — a case whose pallet has shipped is gone with it, and
   * nothing has to say so explicitly.
   */
  const OFF_FLOOR = Symbol('off-floor')

  const carrierRootOf = (world: WorldState, actor: Actor): Actor | undefined | typeof OFF_FLOOR => {
    let current = actor
    for (let depth = 0; depth < 4; depth += 1) {
      const next = current.carriedBy ? world.actors[current.carriedBy] : undefined
      if (!next) return depth === 0 ? undefined : current
      if (!next.visible) return OFF_FLOOR
      current = next
    }
    return current
  }

  /**
   * Mast height as a pure function of absolute time, from the hoist data on the actor.
   *
   * Rise starts on arrival at the bay, descent ends when the event stream says the work
   * is confirmed. No per-frame state: scrub anywhere and the mast is exactly where the
   * data puts it — this replaced the last client-side smoother in the scene.
   */
  const hoistHeight = (actor: Actor, t: number): number => {
    const level = actor.lift ?? 0
    if (level <= 0) return 0
    const full = level * liftPerLevel
    const rise = actor.liftRiseAt
    const span = actor.liftHoistMs
    if (rise === undefined || !span) return full
    if (t <= rise) return 0
    if (t < rise + span) return (full * (t - rise)) / span
    const down = actor.liftDownAt
    if (down !== undefined && t >= down) {
      return Math.max(0, full * (1 - (t - down) / span))
    }
    return full
  }

  const carriers = new Set<string>()
  const baseMatrix = new THREE.Matrix4()
  const joint = new THREE.Matrix4()
  const rotation = new THREE.Matrix4()
  const offset = new THREE.Matrix4()

  // Real freight is rendered by the carried actor. The fallback exposes a carry
  // event whose freight is missing, and uses the same fork anchor as real freight.
  const putFallbackLoad = (actor: Actor, at: Vec3, yaw: number, lift: number, palette: Palette) => {
    if (!actor.carrying || carriers.has(actor.id)) return
    DUMMY.position.set(
      at[0] + Math.sin(yaw) * FORK_Z,
      at[1] + lift + FORK_Y,
      at[2] + Math.cos(yaw) * FORK_Z,
    )
    DUMMY.updateMatrix()
    put(pools.pallet, actor.id, palette.pallet)
    put(pools.palletLoad, actor.id, serviceColor(palette, actor.service))
  }

  const update = (world: WorldState, active: Palette, selectedId: string | null) => {
    for (const family of families) {
      for (const pool of family) {
        pool.used = 0
        pool.ids.fill(undefined)
      }
    }
    selectionRing.visible = false

    // Reverse index of who is carrying something real, built once per frame.
    carriers.clear()
    for (const id in world.actors) {
      const a = world.actors[id]
      if (a.visible && a.carriedBy) carriers.add(a.carriedBy)
    }

    for (const id in world.actors) {
      const actor = world.actors[id]
      if (!actorVisibleInScene(actor, world.t, activeWorkOnly)) continue

      // Carried freight rides its carrier, and the chain can be two deep: a case rides
      // the pallet it was picked into, and the pallet rides the machine. Resolving the
      // whole chain each frame is what keeps a built load together — a case has a slot,
      // not a position, from the moment it comes off the rack.
      const root = carrierRootOf(world, actor)
      if (root === OFF_FLOOR) continue

      let at = displayPos(actor)
      let yaw = actor.handoffPose?.yaw ?? (actor.heading ?? 0) + (actor.reversing ? Math.PI : 0)
      let scale: [number, number, number] = [1, 1, 1]
      if (root && FAMILY_OF[root.kind] === 'robot') {
        const base = displayPos(root)
        yaw = (root.heading ?? 0) + (root.reversing ? Math.PI : 0)
        const slots = ROBOT_SLOTS[root.meta?.robotTop ?? 'tray']
        const slot = slots[(actor.carriedSlot ?? 0) % slots.length]
        const [x, y, z] = slot.at
        at = [
          base[0] + x * Math.cos(yaw) + z * Math.sin(yaw),
          base[1] + y,
          base[2] - x * Math.sin(yaw) + z * Math.cos(yaw),
        ]
        scale = slot.scale
      } else if (root?.kind === 'PICK_CART') {
        const base = displayPos(root)
        yaw = root.heading ?? 0
        const [x, y, z] = CART_LOAD_SLOTS[(actor.carriedSlot ?? 0) % CART_LOAD_SLOTS.length]
        at = [base[0] + x * Math.cos(yaw) + z * Math.sin(yaw), base[1] + y, base[2] - x * Math.sin(yaw) + z * Math.cos(yaw)]
        scale = CART_LOAD_SCALE
      } else if (root) {
        const base = displayPos(root)
        yaw = (root.heading ?? 0) + (root.reversing ? Math.PI : 0)
        const slot = actor.carriedSlot ?? 0
        // Two across, stacked up: how a case pallet is actually built. The load sits on
        // the FORKS, ahead of the machine — the deck offset put a carried pallet in the
        // same spot as the operator, a grey block standing on the rider's body. It also
        // rides the mast: the same eased lift the machine's own forks are drawn at, so a
        // pallet going up to level three visibly goes up with them.
        const across = ((slot % 2) - 0.5) * 0.52
        const up = Math.floor(slot / 2) * 0.44
        const lift = hoistHeight(root, world.t)
        const onForks = FAMILY_OF[root.kind] === 'equipment'
        const forward = onForks ? FORK_Z : 1.6
        at = [
          base[0] + Math.sin(yaw) * forward,
          base[1] + (onForks ? FORK_Y : 0.2) + up + lift,
          base[2] + Math.cos(yaw) * forward,
        ]
        at[0] += Math.cos(yaw) * across
        at[2] -= Math.sin(yaw) * across
      } else if (actor.kind === 'CARTON' && Array.isArray(actor.meta?.palletSize)) {
        // On a pallet a carton is drawn at the size its record gives it, not the size it
        // rides the belt at, so the stack on screen is the stack its events describe. It
        // comes to that size over the lift onto the pallet, not in one frame at the lift's start.
        const [length, height, depth] = actor.meta.palletSize as [number, number, number]
        const move = actor.move
        const lifted = move && move.endTs > move.startTs ? Math.min(1, Math.max(0, (world.t - move.startTs) / (move.endTs - move.startTs))) : 1
        const grow = (to: number) => 1 + (to - 1) * lifted
        scale = [grow(length / CARTON_BOX[0]), grow(height / CARTON_BOX[1]), grow(depth / CARTON_BOX[2])]
      }
      DUMMY.position.set(at[0], at[1], at[2])
      // Facing, not direction of travel: a reversing vehicle points the other way.
      DUMMY.rotation.set(0, yaw, 0)
      if (actor.kind === 'CARTON' && actor.move?.conveyor && world.t < actor.move.endTs) {
        const before = positionAt(actor.move, Math.max(actor.move.startTs, world.t-20))
        const after = positionAt(actor.move, Math.min(actor.move.endTs, world.t+20))
        const run = Math.hypot(after[0]-before[0], after[2]-before[2])
        if (run > 0) DUMMY.rotateX(-Math.atan2(after[1]-before[1],run))
      }
      DUMMY.scale.set(scale[0], scale[1], scale[2])
      DUMMY.updateMatrix()

      const actorFamily = FAMILY_OF[actor.kind]
      if (activeWorkOnly && (actorFamily === 'person' || actorFamily === 'equipment' || actorFamily === 'robot')) {
        // A beacon is explicitly symbolic: keep the person/equipment physically sized,
        // but make active work findable from a facility-wide camera.
        DUMMY.scale.set(markerScale, markerScale, markerScale)
        DUMMY.updateMatrix()
        put(pools.operatorMarker, id, active.selected)
        DUMMY.scale.set(1, 1, 1)
        DUMMY.updateMatrix()
      }

      switch (actorFamily) {
        case 'person': {
          const pushingCart = actor.kind === 'PICK_CART'
          if (pushingCart) {
            put(pools.pickCart, id, active['rack-upright'])
            DUMMY.position.set(at[0] + Math.sin(yaw) * CART_HANDLE_OFFSET, at[1], at[2] + Math.cos(yaw) * CART_HANDLE_OFFSET)
            DUMMY.updateMatrix()
          }
          put(pools.worker, id, active.worker)
          baseMatrix.copy(DUMMY.matrix)
          const motion = motionPhase(actor, world.t)
          const pose = actor.handoffPose
          const swing = pose ? pose.stride : !activeWorkOnly && motion.walking ? Math.sin(motion.distance * Math.PI * 2 / 1.35) * 0.32 : 0
          for (const limb of ['leftLeg', 'rightLeg', 'leftArm', 'rightArm'] as const) {
            const pivot = LIMB_PIVOT[limb]
            const arm = limb === 'leftArm' || limb === 'rightArm'
            const angle = pose && arm ? -pose.reach : pushingCart && arm ? -0.9 :
              swing * (limb === 'leftLeg' || limb === 'rightArm' ? 1 : -1)
            joint.makeTranslation(pivot[0], pivot[1], pivot[2])
            if (pose && arm) {
              const grip = Math.min(1, pose.reach / 0.94)
              joint.multiply(rotation.makeRotationY((limb === 'rightArm' ? 0.13 : -0.05) * grip))
            }
            joint.multiply(rotation.makeRotationX(angle))
              .multiply(offset.makeTranslation(-pivot[0], -pivot[1], -pivot[2]))
            DUMMY.matrix.copy(baseMatrix).multiply(joint)
            put(pools[limb], id, active.worker)
          }
          DUMMY.matrix.copy(baseMatrix)
          break
        }

        case 'equipment': {
          const lift = hoistHeight(actor, world.t)
          const liftsOperator = actor.kind === 'ORDER_PICKER'
          const traveled = motionPhase(actor, world.t).distance * (actor.reversing ? -1 : 1)
          baseMatrix.copy(DUMMY.matrix)
          put(pools.chassis, id, 0)
          for (const { name, center, radius } of pickerWheels) {
            joint.makeTranslation(0, center.y, center.z)
              .multiply(rotation.makeRotationX(traveled / radius))
              .multiply(offset.makeTranslation(0, -center.y, -center.z))
            DUMMY.matrix.copy(baseMatrix).multiply(joint)
            put(pools[name], id, 0)
          }

          // Extend the inner rails just past the raised platform or fork assembly.
          DUMMY.scale.y = Math.max(MAST_TOP, lift + (liftsOperator ? 2.8 : 0.9)) / MAST_TOP
          DUMMY.updateMatrix()
          put(pools.mast, id, 0)
          DUMMY.scale.y = 1
          DUMMY.position.y = at[1] + (liftsOperator ? lift : 0)
          DUMMY.updateMatrix()
          put(pools.carriage, id, 0)
          put(pools.operator, id, 0)
          DUMMY.position.y = at[1] + lift
          DUMMY.updateMatrix()
          put(pools.forks, id, 0)
          putFallbackLoad(actor, at, yaw, lift, active)
          break
        }

        case 'robot': {
          // Light and tablet carry the state colour; the wheels roll with distance, as the
          // OP-24's do; one carrier is drawn, the one the robot's fleet profile fits.
          const traveled = motionPhase(actor, world.t).distance * (actor.reversing ? -1 : 1)
          const state = robotStateColor(active, robotStateAt(actor, world.t))
          baseMatrix.copy(DUMMY.matrix)
          put(pools.amrChassis, id, 0)
          put(pools.amrScreen, id, state)
          put(pools.amrLight, id, state)
          put(actor.meta?.robotTop === 'array' ? pools.amrArray : pools.amrTray, id, 0)
          for (const { pool, center, radius } of robotWheels) {
            joint.makeTranslation(0, center.y, center.z)
              .multiply(rotation.makeRotationX(traveled / radius))
              .multiply(offset.makeTranslation(0, -center.y, -center.z))
            DUMMY.matrix.copy(baseMatrix).multiply(joint)
            put(pools[pool], id, 0)
          }
          DUMMY.matrix.copy(baseMatrix)
          break
        }

        case 'tote': {
          const bank = actor.meta?.componentId
          const model = typeof bank === 'string' ? bankTotes.get(bank) : undefined
          if (model) {
            // Shuttle moves translate a rack-aligned load. A lateral transfer is not a turn.
            DUMMY.matrix.makeTranslation(...at)
          }
          put(model ?? pools.tote, id, serviceColor(active, actor.service))
          break
        }

        case 'case':
          put(pools.case, id, serviceColor(active, actor.service))
          break

        case 'carton':
          put(pools.carton, id, serviceColor(active, actor.service))
          break

        case 'pallet': {
          put(pools.pallet, id, active.pallet)
          const layers = Number(actor.meta?.layers)
          if (layers > 0) {
            // A pallet of cartons stands as high as its stack and covers its footprint: the
            // height and the footprint its event gives, else its layers at the drawn carton's
            // height on a metre square. The load box is 1.0 m long, 0.75 m tall from 0.175 m
            // up and 0.85 m deep, so it is stretched to match.
            const tall = Number(actor.meta?.stackHeight) > 0 ? Number(actor.meta?.stackHeight) : layers * CARTON_BOX[1]
            const sy = tall / 0.75
            const foot = actor.meta?.stackFootprint as [number, number] | undefined
            const [long, deep] = Array.isArray(foot) && foot.length === 2 && foot.every((v) => typeof v === 'number' && v > 0) ? foot : [1.0, 1.0]
            DUMMY.scale.set(scale[0] * long, scale[1] * sy, (scale[2] * deep) / 0.85)
            DUMMY.position.y += 0.175 * (1 - sy)
            DUMMY.updateMatrix()
            put(pools.palletLoad, id, serviceColor(active, actor.service))
            DUMMY.position.y -= 0.175 * (1 - sy)
            DUMMY.scale.set(scale[0], scale[1], scale[2])
            DUMMY.updateMatrix()
          } else {
            put(pools.palletLoad, id, serviceColor(active, actor.service))
          }
          break
        }

        case 'truck': {
          // Two halves, hinged at the kingpin: the trailer from its doors, the tractor from
          // the hinge, each at its own yaw (`scene/rig.ts`).
          const pose = rigPose(at, yaw, actor.move, actor.reversing === true, world.t, KINGPIN_M, STEER_FROM_KINGPIN_M)
          DUMMY.rotation.set(0, pose.trailerYaw, 0)
          DUMMY.updateMatrix()
          put(pools.trailer, id, 0)
          DUMMY.position.set(pose.kingpin[0], pose.kingpin[1], pose.kingpin[2])
          DUMMY.rotation.set(0, pose.tractorYaw, 0)
          DUMMY.updateMatrix()
          put(pools.tractor, id, 0)
          break
        }
      }

      if (id === selectedId) {
        selectionRing.visible = true
        selectionRing.position.set(at[0], at[1] + 0.08, at[2])
        ;(selectionRing.material as THREE.MeshBasicMaterial).color.setHex(active.selected)
      }
    }

    for (const family of families) {
      for (const pool of family) {
        pool.mesh.count = pool.used
        pool.mesh.boundingSphere = null
        pool.mesh.instanceMatrix.needsUpdate = true
        if (pool.mesh.instanceColor) pool.mesh.instanceColor.needsUpdate = true
      }
    }
  }

  const retint = (next: Palette) => {
    ;(selectionRing.material as THREE.MeshBasicMaterial).color.setHex(next.selected)
    livery(next)
  }

  const actorAt = (mesh: THREE.InstancedMesh, instanceId: number): string | undefined => {
    for (const family of families) {
      for (const pool of family) {
        if (pool.mesh === mesh) return pool.ids[instanceId]
      }
    }
    return undefined
  }

  const dispose = () => {
    for (const family of families) {
      for (const pool of family) {
        pool.mesh.geometry.dispose()
        if (pool.tinted) (pool.mesh.material as THREE.Material).dispose()
      }
    }
    selectionRing.geometry.dispose()
    ;(selectionRing.material as THREE.Material).dispose()
  }

  return {
    group,
    renderedFleet: () => Object.fromEntries((['worker','amrChassis'] as const).map(name => {
      const mesh = pools[name][0]?.mesh
      return [name, Array.from({ length: Math.min(mesh?.count ?? 0, 8) }, (_, i) => {
        const matrix = new THREE.Matrix4()
        mesh.getMatrixAt(i, matrix)
        return [matrix.elements[12], matrix.elements[14]]
      })]
    })),
    visiblePickCarts: () => pools.pickCart[0].mesh.count,
    visibleTruckRigs: () => pools.tractor[0]?.mesh.count ?? 0,
    // Parts too small to aim at (masts, forks) are left out; every actor is still
    // reachable through its body or its load.
    pickTargets: [
      ...pools.chassis.map((p) => p.mesh),
      ...pools.amrChassis.map((p) => p.mesh),
      ...pools.carriage.map((p) => p.mesh),
      ...pools.worker.map((p) => p.mesh),
      ...pools.pickCart.map((p) => p.mesh),
      ...pools.operatorMarker.map((p) => p.mesh),
      ...pools.tote.map((p) => p.mesh),
      ...Array.from(bankTotes.values()).flat().map(p => p.mesh),
      ...pools.carton.map((p) => p.mesh),
      ...pools.palletLoad.map((p) => p.mesh),
      ...pools.trailer.map((p) => p.mesh),
      ...pools.tractor.map((p) => p.mesh),
    ],
    update,
    actorAt,
    retint,
    dispose,
  }
}
