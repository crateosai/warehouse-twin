import type { Dataset, MasterData, TwinEvent } from './replay.ts'

type Balance = Record<string, number>
const owns = (map: object | undefined, key: string) => !!map && Object.prototype.hasOwnProperty.call(map, key)
const detailText = ['lot', 'status', 'lpn', 'expiry'] as const

/**
 * Lot, status, container and expiry rows behind the opening counts. The counts stay the
 * record replay balances use; where rows exist for a bin and SKU they must add up to its count.
 * Nothing here reads a lot, a status or an expiry date.
 */
export function inventoryDetailProblems(master: MasterData): string[] {
  const rows: unknown = master.inventoryDetail
  if (rows === undefined) return []
  if (!Array.isArray(rows)) return ['master.inventoryDetail must be an array of rows with location, sku and qty']
  const problems: string[] = []
  const totals = new Map<string, { location: string; sku: string; qty: number; rows: number }>()
  rows.forEach((row: unknown, index) => {
    const label = `master.inventoryDetail row ${index + 1}`
    if (!row || typeof row !== 'object' || Array.isArray(row)) {
      problems.push(`${label} must be an object with location, sku and qty`)
      return
    }
    const { location, sku, qty } = row as Record<string, unknown>
    const before = problems.length
    if (typeof location !== 'string' || !owns(master.locations, location)) problems.push(`${label}: unknown location "${String(location)}"`)
    if (typeof sku !== 'string' || !owns(master.skus, sku)) problems.push(`${label}: unknown sku "${String(sku)}"`)
    if (typeof qty !== 'number' || !Number.isSafeInteger(qty) || qty < 0) {
      problems.push(`${label}: qty must be a whole non-negative count in the item's lowest pickable unit`)
    }
    for (const field of detailText) {
      const value = (row as Record<string, unknown>)[field]
      if (value !== undefined && typeof value !== 'string') problems.push(`${label}: ${field} must be text`)
    }
    if (problems.length > before) return
    const key = location + '|' + sku
    const total = totals.get(key) ?? { location: location as string, sku: sku as string, qty: 0, rows: 0 }
    total.qty += qty as number
    total.rows += 1
    totals.set(key, total)
  })
  if (problems.length) return problems
  for (const [key, total] of totals) {
    const opening = owns(master.inventory, key) ? master.inventory[key] : undefined
    if (opening === total.qty || (opening === undefined && total.qty === 0)) continue
    const difference = Math.abs(total.qty - (opening ?? 0))
    problems.push(
      'Stock unconfirmed · ' +
        (opening === undefined
          ? 'Inventory detail lists ' + total.qty + (total.qty === 1 ? ' unit' : ' units') + ' without an opening count'
          : 'Inventory detail differs from the opening count by ' + difference + (difference === 1 ? ' unit' : ' units')) +
        '. Bin ' + total.location + ' · SKU ' + total.sku + ' · opening ' + (opening ?? 'unspecified') +
        ' · detail ' + total.qty + ' in ' + total.rows + (total.rows === 1 ? ' row' : ' rows') +
        ' · site ' + (master.facility?.id ?? 'unspecified') +
        '. Check the detail rows against the opening balances in the source files.',
    )
  }
  return problems
}

// The importer and playhead must debit the same bin, including goods-to-person picks.
export function applyStock(balance: Balance, e: TwinEvent, opening?: Balance): string | undefined {
  let from: string | undefined
  let to: string | undefined
  switch (e.type) {
    case 'PICK_CONFIRM':
      from = e.payload?.inventoryFrom ?? e.fromLoc
      break
    case 'RECEIPT_SCAN':
      to = e.toLoc
      break
    case 'PUTAWAY_CONFIRM':
    case 'REPLEN_CONFIRM':
    case 'ASRS_DECANT':
      from = e.fromLoc
      to = e.toLoc
      if (!from || !to)
        return `Transfer needs both source and destination bins · ${from || 'missing'} → ${to || 'missing'} · SKU ${e.refs.sku ?? 'missing'} · quantity ${e.payload?.qty ?? 'missing'}`
      break
    default:
      return
  }
  const sku = e.refs.sku
  const qty = e.payload?.qty
  if (!sku || qty === undefined || (!from && !to)) return 'Missing bin, SKU or stock quantity'
  if (qty === 0) return
  if (!Number.isFinite(qty) || qty < 0) return 'Invalid stock quantity'
  if (from) {
    const key = from + '|' + sku
    const available = balance[key]
    if (opening && (available === undefined || available < qty)) {
      const reason =
        available === undefined
          ? 'Missing opening stock and no preceding receipt'
          : (e.type === 'PICK_CONFIRM' ? 'Pick' : 'Transfer') +
            ' exceeds available stock by ' +
            (qty - available) +
            (qty - available === 1 ? ' unit' : ' units')
      return (
        reason +
        '. Bin ' +
        from +
        ' · SKU ' +
        sku +
        ' · opening ' +
        (opening[key] ?? 'unspecified') +
        ' · available ' +
        (available ?? 'unknown') +
        ' · requested ' +
        qty
      )
    }
    balance[key] = (available ?? 0) - qty
  }
  if (to) {
    const key = to + '|' + sku
    balance[key] = (balance[key] ?? 0) + qty
  }
}

export function stockProblems({ master, events }: Dataset): string[] {
  const balance = { ...master.inventory }
  for (const event of events) {
    const issue = applyStock(balance, event, master.inventory)
    if (issue) {
      const time = new Date(event.ts)
      return [
        'Stock unconfirmed · ' +
          issue +
          ' · site ' +
          master.facility.id +
          ' · ' +
          event.type +
          ' ' +
          event.id +
          ' · ' +
          (Number.isFinite(time.valueOf()) ? time.toISOString() : event.ts) +
          '. Check opening balances and earlier movements in the source files.',
      ]
    }
  }
  return []
}
