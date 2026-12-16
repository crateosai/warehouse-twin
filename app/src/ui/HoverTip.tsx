/**
 * Hover tooltip — the record behind whatever the cursor is over.
 *
 * Follows the pointer in screen space rather than being anchored in the scene, so it
 * stays readable at any camera angle and costs nothing to project.
 */

import { useEffect, useState } from 'react'

import type { LoadedDataset } from '../runtime/load'
import { engine, useTwinStore } from '../store'

export function HoverTip({ dataset }: { dataset: LoadedDataset }) {
  const hoveredActorId = useTwinStore((s) => s.hoveredActorId)
  const [point, setPoint] = useState({ x: 0, y: 0 })

  useEffect(() => {
    if (!hoveredActorId) return
    const onMove = (event: PointerEvent) => setPoint({ x: event.clientX, y: event.clientY })
    window.addEventListener('pointermove', onMove)
    return () => window.removeEventListener('pointermove', onMove)
  }, [hoveredActorId])

  if (!hoveredActorId) return null

  const actor = engine.world()?.actors[hoveredActorId]
  if (!actor) return null

  const meta = actor.meta ?? {}
  const order = meta.orderId ? dataset.master.orders[String(meta.orderId)] : undefined
  const sku = meta.sku ? dataset.master.skus[String(meta.sku)] : undefined

  const rows: [string, string][] = []
  if (meta.activity) rows.push(['Activity', String(meta.activity)])
  if (order) rows.push(['Order', `${order.id} · ${order.service}`])
  if (sku) rows.push(['SKU', `${sku.id} · ${sku.name}`])
  if (meta.waveId) rows.push(['Wave', String(meta.waveId)])
  if (meta.loadId) rows.push(['Load', String(meta.loadId)])
  if (meta.laneId) rows.push(['Lane', String(meta.laneId)])
  if (meta.doorId) rows.push(['Door', String(meta.doorId)])
  if (meta.equipment) rows.push(['Equipment', String(meta.equipment)])

  // Flip to the other side of the cursor near the viewport edges.
  const flipX = point.x > window.innerWidth - 280
  const flipY = point.y > window.innerHeight - 200

  return (
    <div
      className="pointer-events-none fixed z-50 max-w-[17rem] rounded-md border border-border bg-card px-2.5 py-1.5 shadow-lg"
      style={{
        left: point.x + (flipX ? -12 : 14),
        top: point.y + (flipY ? -12 : 14),
        transform: `translate(${flipX ? '-100%' : '0'}, ${flipY ? '-100%' : '0'})`,
      }}
    >
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-mono text-xs font-medium text-foreground">{actor.id}</span>
        <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
          {actor.kind}
        </span>
      </div>
      {rows.length > 0 && (
        <dl className="mt-1 space-y-0.5">
          {rows.map(([label, value]) => (
            <div key={label} className="flex justify-between gap-3">
              <dt className="text-[10px] text-muted-foreground">{label}</dt>
              <dd className="truncate text-right font-mono text-[10px] text-foreground">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <p className="mt-1 text-[10px] text-muted-foreground">Click to pin</p>
    </div>
  )
}
