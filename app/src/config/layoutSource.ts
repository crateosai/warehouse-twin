/**
 * Where a bundle's layout came from, and what that lets a viewer say about it.
 *
 * The header, the quality panel and the legend all describe the building. They used to read
 * `layout.mode`, which has two values and called a transcribed drawing "inferred" and "not a
 * physical floor plan". They read the bundle's own `layout.source` now, and fall back to
 * `mode` only for bundles compiled before it existed.
 */

import type { DatasetMeta, LayoutSource } from '../contracts/replay'

/** The bundle's layout source, or the one its older `mode` implies. */
export function layoutSourceOf(meta: Pick<DatasetMeta, 'layout' | 'source' | 'grounding'>): LayoutSource | undefined {
  const layout = meta.layout
  if (layout?.source) return layout.source
  if (layout?.mode === 'inferred') return { kind: 'address-inference', status: 'installed' }
  if (layout?.mode === 'site-map') return { kind: 'site-map', status: 'installed' }
  if (meta.grounding?.layout === 'synthetic') return { kind: 'synthetic', status: 'installed' }
  return meta.source?.kind === 'imported' ? undefined : { kind: 'synthetic', status: 'installed' }
}

/** Surveyed or CAD coordinates are the only ones whose exactness is worth a percentage. */
export function reportsExactCoordinates(source: LayoutSource | undefined): boolean {
  return source?.kind === 'survey' || source?.kind === 'cad' || source?.kind === 'site-map'
}

/** A short chip label; none for a synthetic building, which needs no qualifier. */
export function layoutSourceLabel(meta: Pick<DatasetMeta, 'layout' | 'source'>): string | undefined {
  const source = layoutSourceOf(meta)
  if (!source || source.kind === 'synthetic') return undefined
  const proposed = source.status === 'proposed'
  switch (source.kind) {
    case 'address-inference': return 'Inferred layout'
    case 'drawing': return proposed ? 'Proposed plan' : 'Plan drawing'
    case 'cad': return proposed ? 'Proposed CAD plan' : 'CAD plan'
    case 'survey': return 'Surveyed layout'
    case 'site-map':
      if (proposed) return 'Proposed site map'
      return meta.layout?.grounding?.status === 'complete' ? 'Site map' : 'Site map · partial'
  }
}

/** One sentence saying what the geometry is and is not. */
export function layoutSourceDescription(meta: Pick<DatasetMeta, 'layout' | 'source'>): string | undefined {
  const source = layoutSourceOf(meta)
  if (!source) return undefined
  const from = source.reference ? ` from ${source.reference}` : ''
  const proposal = source.status === 'proposed'
    ? ' It is a proposal, not the racking as installed.'
    : ''
  switch (source.kind) {
    case 'address-inference':
      return 'Arranged from location addresses and movement between them; this is not a physical floor plan.'
    case 'drawing':
      return `Transcribed${from || ' from a supplied drawing'}; not surveyed.${proposal}`
    case 'cad':
      return `Taken${from || ' from a CAD drawing'}.${proposal}`
    case 'survey':
      return `Surveyed coordinates${from}.`
    case 'site-map':
      if (meta.layout?.grounding?.status === 'complete') {
        return `All replay locations and corridors are grounded in the supplied site map${from}.${proposal}`
      }
      return `A site map was supplied${from}, but some replay geometry remains inferred.${proposal}`
    case 'synthetic':
      return 'A generated building; it belongs to no customer.'
  }
}
