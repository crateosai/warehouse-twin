/**
 * What a bundle is, read from what it carries.
 *
 * The viewer used to branch on `meta.source.kind` — imported or synthetic — for things that
 * depend on content: how far the fog sits, which cameras to offer, whether operators are
 * known continuously. A customer twin can be imported and still carry a generated building,
 * or a position feed. These read the content instead. The only `source.kind` reads left are the
 * fallbacks here and in `layoutSource.ts`, for bundles compiled before the content existed.
 */

import type { DatasetMeta } from '../contracts/replay'
import { layoutSourceOf } from './layoutSource'

/** The building came from the generator, so its areas, cameras and flights are the generator's. */
export function isGeneratedBuilding(meta: Pick<DatasetMeta, 'layout' | 'source' | 'grounding'>): boolean {
  return layoutSourceOf(meta)?.kind === 'synthetic'
}

/**
 * Whether operators are known only while a task records them. A position feed is imported and
 * still continuous. Imported bundles compiled before the flag existed were all task exports.
 */
export function presenceIsTaskObserved(meta: Pick<DatasetMeta, 'presentation' | 'source'>): boolean {
  const basis = meta.presentation?.features.operatorPresence?.basis
  return basis ? basis === 'task-observed' : meta.source?.kind === 'imported'
}
