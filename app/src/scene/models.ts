import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { readAssetLibrary } from '../contracts/asset-library'

export interface ModelPart {
  geometry: THREE.BufferGeometry
  material: THREE.Material
}

export const PICKER_WHEELS = ['leftWheel', 'rightWheel', 'frontLeftRoller', 'frontRightRoller', 'rearLeftRoller', 'rearRightRoller'] as const
export const AMR_WHEELS = ['leftWheel', 'rightWheel'] as const
export const AMR_NODES = ['chassis', 'screen', 'light', ...AMR_WHEELS, 'tray', 'array'] as const
export type AmrPart = (typeof AMR_NODES)[number]

type WorkerPart = 'body' | 'leftLeg' | 'rightLeg' | 'leftArm' | 'rightArm'
type PickerPart = 'chassis' | 'mast' | 'carriage' | 'forks' | (typeof PICKER_WHEELS)[number]

export interface ActorModels {
  worker: Record<WorkerPart, ModelPart[]>
  orderPicker: Record<PickerPart, ModelPart[]>
  pallet: ModelPart[]
  tractor: ModelPart[]
  trailer: ModelPart[]
  amr?: Record<AmrPart, ModelPart[]>
  fixtures: ReadonlyMap<string, THREE.Object3D>
}

function namedModelParts<K extends string>(root: THREE.Object3D, names: readonly K[], model: string): Record<K, ModelPart[]> {
  root.updateMatrixWorld(true)
  const result = {} as Record<K, ModelPart[]>
  for (const name of names) {
    const group = root.children.find(child => child.name === name)
    if (!group) throw new Error(`${model} model is missing ${name}`)
    const groups = new Map<THREE.Material, THREE.BufferGeometry[]>()
    group.traverse((child) => {
      if (!(child instanceof THREE.Mesh) || Array.isArray(child.material)) return
      const geometry = child.geometry.clone().applyMatrix4(child.matrixWorld)
      groups.set(child.material, [...(groups.get(child.material) ?? []), geometry])
    })
    result[name] = [...groups].flatMap(([material, parts]) => {
      const merged = parts.length > 1 ? mergeGeometries(parts) : parts[0]
      return merged ? [{ material, geometry: merged }] : parts.map(geometry => ({ material, geometry }))
    })
    if (!result[name].length) throw new Error(`${model} part ${name} contains no geometry`)
  }
  return result
}

const surface = (color: number) => new THREE.MeshStandardMaterial({ color, roughness: 0.76 })
const vest = surface(0xe5a941)
const uniform = surface(0x374b60)
const machine = surface(0xe3a427)
const steel = surface(0x414952)
const tyre = surface(0x292b31)
const wood = surface(0xb78553)

function box(size: [number, number, number], position: [number, number, number], material: THREE.Material): ModelPart {
  return { geometry: new THREE.BoxGeometry(...size).translate(...position), material }
}

function wheel(x: number, y: number, z: number, radius: number): ModelPart {
  return {
    geometry: new THREE.CylinderGeometry(radius, radius, 0.12, 10).rotateZ(Math.PI / 2).translate(x, y, z),
    material: tyre,
  }
}

export async function loadModelLibrary(baseUrl = 'models/', requested: readonly string[]): Promise<ReadonlyMap<string, THREE.Object3D>> {
  const base = new URL(baseUrl, document.baseURI)
  const response = await fetch(new URL('library.json', base))
  if (!response.ok) throw new Error(`Model library returned HTTP ${response.status}`)
  const ids = new Set(readAssetLibrary(await response.json()).map(entry => entry.id))
  const loader = new GLTFLoader()
  return new Map(await Promise.all([...new Set(requested)].map(async id => {
    if (!ids.has(id)) throw new Error(`Unknown library model ${id}`)
    const { scene } = await loader.loadAsync(new URL(`${id}.glb`, base).href)
    return [id, scene] as const
  })))
}

export async function loadActorModels(baseUrl = 'models/', fixtureIds: readonly string[] = [], includeRobot = true): Promise<ActorModels> {
  const requested = includeRobot ? ['semi-truck', 'amr', ...fixtureIds] : ['semi-truck', ...fixtureIds]
  const loaded = await loadModelLibrary(baseUrl, requested)
  const robot = includeRobot ? loaded.get('amr') : undefined
  const truck = loaded.get('semi-truck')
  if (!truck) throw new Error('The truck model did not load')
  const { Tractor, Trailer } = namedModelParts(truck, ['Tractor', 'Trailer'] as const, 'Semi-truck')
  return {
    worker: {
      body: [box([0.38, 0.58, 0.25], [0, 1.17, 0], vest), box([0.23, 0.25, 0.23], [0, 1.61, 0], uniform)],
      rightLeg: [box([0.12, 0.68, 0.13], [-0.11, 0.36, 0], uniform)],
      leftLeg: [box([0.12, 0.68, 0.13], [0.11, 0.36, 0], uniform)],
      rightArm: [box([0.105, 0.55, 0.105], [-0.25, 1.15, 0], uniform)],
      leftArm: [box([0.105, 0.55, 0.105], [0.25, 1.15, 0], uniform)],
    },
    orderPicker: {
      chassis: [box([0.9, 0.55, 1.5], [0, 0.4, -0.3], machine)],
      mast: [box([0.52, 1.8, 0.12], [0, 1, 0.38], steel)],
      carriage: [box([0.58, 0.28, 0.12], [0, 0.3, 0.5], steel)],
      forks: [box([0.12, 0.06, 0.86], [-0.22, 0.16, 0.89], steel), box([0.12, 0.06, 0.86], [0.22, 0.16, 0.89], steel)],
      leftWheel: [wheel(-0.43, 0.21, -0.64, 0.21)],
      rightWheel: [wheel(0.43, 0.21, -0.64, 0.21)],
      frontLeftRoller: [wheel(-0.34, 0.12, 0.37, 0.12)],
      frontRightRoller: [wheel(0.34, 0.12, 0.37, 0.12)],
      rearLeftRoller: [wheel(-0.34, 0.12, -0.92, 0.12)],
      rearRightRoller: [wheel(0.34, 0.12, -0.92, 0.12)],
    },
    pallet: [box([1.2, 0.15, 1], [0, 0.075, 0], wood)],
    tractor: Tractor,
    trailer: Trailer,
    amr: robot ? namedModelParts(robot, AMR_NODES, 'AMR') : undefined,
    fixtures: loaded,
  }
}
