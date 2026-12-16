import type { MasterData } from './replay.ts'

export interface EpcisIdentifiers {
  readPoints?: Record<string, string>
  epcClasses?: Record<string, string>
}

export const twinNamespace = 'urn:crateos:twin:'
const absoluteUri = /^[a-z][a-z0-9+.-]*:(?:[a-z0-9._~:\/?#[\]@!$&'()*+,;=-]|%[a-f\d]{2})+$/i

function isAbsoluteUri(value: unknown): value is string {
  if (typeof value !== 'string' || !absoluteUri.test(value)) return false
  try {
    new URL(value)
    return true
  } catch {
    return false
  }
}

export function validateEpcisIdentifiers(input: unknown, master: MasterData): void {
  if (input === undefined) return
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new Error('expected an object')

  for (const [kind, values] of Object.entries(input)) {
    const local = kind === 'readPoints' ? master.locations : kind === 'epcClasses' ? master.skus : undefined
    if (!local) throw new Error(`unknown mapping ${kind}`)
    if (!values || typeof values !== 'object' || Array.isArray(values)) throw new Error(`${kind} must be an object`)

    const identifiers = new Set<string>()
    for (const [id, uri] of Object.entries(values)) {
      if (!Object.prototype.hasOwnProperty.call(local, id)) throw new Error(`${kind} references unknown local ID ${id}`)
      if (!isAbsoluteUri(uri) || uri.toLowerCase().startsWith(twinNamespace)) {
        throw new Error(`${kind}.${id} must use an absolute URI outside the reserved Twin namespace`)
      }
      if (identifiers.has(uri)) throw new Error(`${kind} maps multiple local IDs to ${uri}`)
      identifiers.add(uri)
    }
  }
}

export const indexEpcisIdentifiers = (mapping?: Record<string, string>): ReadonlyMap<string, string> =>
  new Map(Object.entries(mapping ?? {}).map(([local, external]) => [external, local]))

export const mappedEpcisIdentifier = (mapping: Record<string, string> | undefined, local: string): string | undefined =>
  mapping && Object.prototype.hasOwnProperty.call(mapping, local) ? mapping[local] : undefined
