import type { FlowModule } from '../contracts/replay'
import { applyMotion, mergeMeta } from './shared'

export const sorter: FlowModule = {
  id: 'sorter',
  eventTypes: ['SORT_DIVERT'],
  reduce(draft, event, context) {
    const freight = applyMotion(draft, event, context)
    if (!freight) return
    freight.carrying = false
    mergeMeta(freight, { activity: `Divert to ${event.toLoc ?? ''}`.trim() })
  },
}
