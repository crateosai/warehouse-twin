import type { EventRefs, MasterData } from './replay.ts'

const owns = (map: object, key: string) => Object.prototype.hasOwnProperty.call(map, key)

export function orderLineIds(orders: MasterData['orders']): Set<string> {
  return new Set(Object.values(orders).flatMap(order => order.lines.map(line => line.id)))
}

export function* unknownEventReferences(refs: EventRefs, master: MasterData, lines: ReadonlySet<string>): Iterable<string> {
  if (refs.orderId && !owns(master.orders, refs.orderId)) yield `unknown orderId "${refs.orderId}"`
  if (refs.orderLineId && !lines.has(refs.orderLineId)) yield `unknown orderLineId "${refs.orderLineId}"`
  if (refs.loadId && !owns(master.loads, refs.loadId)) yield `unknown loadId "${refs.loadId}"`
  if (refs.trailerId && !owns(master.trailers, refs.trailerId)) yield `unknown trailerId "${refs.trailerId}"`
  if (refs.sku && !owns(master.skus, refs.sku)) yield `unknown sku "${refs.sku}"`
}
