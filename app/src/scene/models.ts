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
  const requested = ['worker', 'order-picker', 'pallet', 'semi-truck', ...fixtureIds]
  if (includeRobot) requested.push('amr')
  return assembleActorModels(await loadModelLibrary(baseUrl, requested), includeRobot)
}

export function assembleActorModels(loaded: ReadonlyMap<string, THREE.Object3D>, includeRobot: boolean): ActorModels {
  function required(id: string) {
    const model = loaded.get(id)
    if (!model) throw new Error('Missing actor model: ' + id)
    return model
  }
  const { Tractor, Trailer } = namedModelParts(required('semi-truck'), ['Tractor', 'Trailer'] as const, 'Semi-truck')
  return {
    worker: namedModelParts(required('worker'), ['body', 'leftLeg', 'rightLeg', 'leftArm', 'rightArm'] as const, 'Worker'),
    orderPicker: namedModelParts(required('order-picker'), ['chassis', 'mast', 'carriage', 'forks', ...PICKER_WHEELS] as const, 'Order picker'),
    pallet: namedModelParts(required('pallet'), ['deck'] as const, 'Pallet').deck,
    tractor: Tractor,
    trailer: Trailer,
    amr: includeRobot ? namedModelParts(required('amr'), AMR_NODES, 'AMR') : undefined,
    fixtures: loaded,
  }
}
