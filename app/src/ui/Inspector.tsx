/**
 * Inspector — the pinned entity's real underlying record.
 *
 * This is the "it's real data" proof. Everything shown is looked up from
 * `MasterData` and the handling ledger by the ids the actor is carrying; nothing is
 * summarised or invented for display. If a field is absent it is absent in the dataset.
 */

import { X } from 'lucide-react'

import { formatSiteTime } from '../runtime/clock'
import { displayPos } from '../runtime/reduce'
import type { LoadedDataset } from '../runtime/load'
import type { Actor, HandlingTask } from '../contracts/replay'
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, ScrollArea } from '@/ui/primitives'
import { engine, useTwinStore } from '../store'

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  if (value === undefined || value === null || value === '') return null
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-border/60 py-1 last:border-0">
      <span className="shrink-0 text-[11px] uppercase tracking-wide text-muted-foreground">
        {label}
      </span>
      <span className="text-right font-mono text-xs text-foreground">{value}</span>
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h4 className="mb-1 text-xs font-semibold text-foreground">{title}</h4>
      <div className="rounded-md border border-border bg-muted/40 px-2.5 py-1">{children}</div>
    </div>
  )
}

function LedgerRow({ task }: { task: HandlingTask }) {
  const total = task.travelMs + task.handleMs
  const travelShare = total > 0 ? Math.round((task.travelMs / total) * 100) : 0
  return (
    <div className="border-b border-border/60 py-1.5 last:border-0">
      <div className="flex items-center justify-between">
        <span className="font-mono text-[11px] text-foreground">{task.id}</span>
        <Badge variant={task.status === 'DONE' ? 'secondary' : 'destructive'}>{task.status}</Badge>
      </div>
      <div className="mt-0.5 flex justify-between font-mono text-[10px] text-muted-foreground">
        <span>
          {task.qty} × {task.sku}
        </span>
        <span>
          travel {Math.round(task.travelMs / 1000)}s · handle {Math.round(task.handleMs / 1000)}s (
          {travelShare}% travel)
        </span>
      </div>
    </div>
  )
}

/** A span of time as h:mm. */
function hm(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}`
}

interface CartonAboard {
  lpn: string
  orderId?: string
  service?: string
}

/**
 * A robot's card: its mission, the cartons aboard and the day so far. Everything is
 * read from the robot's own events and its `MISSION` rows, up to the clock: utilization is the
 * share of the day so far it spent on a mission, induct to drop-off, which is what a robot
 * rented by the month is paid for.
 */
function RobotSections({ actor, dataset, t }: { actor: Actor; dataset: LoadedDataset; t: number }) {
  const meta = actor.meta ?? {}
  const world = engine.world()
  const cartons = Array.isArray(meta.cartons) ? (meta.cartons as CartonAboard[]) : []
  const start = dataset.meta.windowStart
  const elapsed = Math.max(0, t - start)
  const busy = (dataset.handlingByOperator.get(actor.id) ?? [])
    .filter((task) => task.type === 'MISSION')
    .reduce((sum, task) => sum + Math.max(0, Math.min(task.endTs, t) - Math.max(task.startTs, start)), 0)
  const waited = Number(meta.waitedMs ?? 0)
  return (
    <>
      <Section title="Mission (FMS)">
        {meta.mission ? (
          <>
            <Field label="Mission" value={String(meta.mission)} />
            <Field
              label="Inducted"
              value={`${formatSiteTime(Number(meta.missionStart))}${meta.station ? ` at ${String(meta.station)}` : ''}`}
            />
            <Field label="Picking with" value={meta.picker ? String(meta.picker) : undefined} />
            <Field label="Picked so far" value={`${Number(meta.missionLines ?? 0)} lines, ${Number(meta.missionUnits ?? 0)} units`} />
            {cartons.map((carton) => (
              <Field
                key={carton.lpn}
                label={carton.lpn}
                value={`${carton.orderId ?? ''} · ${(carton.service ?? '').toLowerCase()} · ${Number(world?.actors[carton.lpn]?.meta?.linesPicked ?? 0)} lines`}
              />
            ))}
          </>
        ) : (
          <Field label="Mission" value="None now" />
        )}
      </Section>
      <Section title="Today">
        <Field label="Missions done" value={Number(meta.missionsDone ?? 0)} />
        <Field label="Cartons delivered" value={Number(meta.cartonsDelivered ?? 0)} />
        {elapsed > 0 && (
          <Field label="Utilization" value={`${Math.round((100 * busy) / elapsed)}% on a mission (${hm(busy)} of ${hm(elapsed)})`} />
        )}
        {busy > 0 && (
          <Field label="Waiting for a person" value={`${hm(waited)} (${Math.round((100 * waited) / busy)}% of mission time)`} />
        )}
      </Section>
    </>
  )
}

export function Inspector({ dataset }: { dataset: LoadedDataset }) {
  const selectedActorId = useTwinStore((s) => s.selectedActorId)
  const select = useTwinStore((s) => s.select)
  // Re-read on every UI tick so the pinned record follows the clock.
  const ui = useTwinStore((s) => s.ui)

  if (!selectedActorId) return null

  const world = engine.world()
  const actor: Actor | undefined = world?.actors[selectedActorId]
  const master = dataset.master
  const meta = actor?.meta ?? {}

  const order = meta.orderId ? master.orders[String(meta.orderId)] : undefined
  const load = meta.loadId ? master.loads[String(meta.loadId)] : undefined
  const trailer = meta.trailerId ? master.trailers[String(meta.trailerId)] : undefined
  const sku = meta.sku ? master.skus[String(meta.sku)] : undefined
  const resource = master.resources[selectedActorId]
  const carrier = load ? master.carriers?.[load.carrier] : trailer ? master.carriers?.[trailer.carrier] : undefined

  const ledger = (dataset.handlingByOperator.get(selectedActorId) ?? [])
    .filter((task) => task.endTs <= (ui?.t ?? Number.POSITIVE_INFINITY))
    .slice(-6)
    .reverse()

  return (
    <Card className="pointer-events-auto flex h-full w-[23rem] flex-col border-border bg-card shadow-lg">
      <CardHeader className="flex-row items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="min-w-0">
          <CardTitle className="truncate font-mono text-sm font-semibold">{selectedActorId}</CardTitle>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {String(meta.activity ?? actor?.kind ?? 'No longer on the floor')}
          </p>
        </div>
        <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0" onClick={() => select(null)} aria-label="Close inspector">
          <X className="h-4 w-4" />
        </Button>
      </CardHeader>

      <CardContent className="min-h-0 flex-1 p-0">
        <ScrollArea className="h-full px-4 pb-4">
          <div className="space-y-3 pt-3">
            {!actor && (
              <p className="rounded-md border border-border bg-muted/40 px-2.5 py-2 text-xs text-muted-foreground">
                This actor is not present at the current time. Scrub to when it was active.
              </p>
            )}

            {actor && (
              <Section title="Actor">
                <Field label="Kind" value={actor.kind} />
                <Field label="Service" value={actor.service} />
                <Field
                  label="Position"
                  value={`${displayPos(actor)[0].toFixed(1)}, ${displayPos(actor)[2].toFixed(1)}`}
                />
                {resource && <Field label="Role" value={resource.role} />}
                {resource?.equipment && <Field label="Equipment" value={resource.equipment} />}
                {resource?.maxLevel !== undefined && actor.kind !== 'AMR' && (
                  <Field label="Max reach" value={`level ${resource.maxLevel}`} />
                )}
                {actor.move && (
                  <Field
                    label="Moving until"
                    value={formatSiteTime(actor.move.endTs)}
                  />
                )}
              </Section>
            )}

            {actor && actor.kind === 'AMR' && <RobotSections actor={actor} dataset={dataset} t={ui?.t ?? dataset.meta.windowStart} />}

            {actor && resource?.role === 'ZONE_PICKER' && (
              <Section title="Zone associate">
                <Field label="Zone" value={meta.robotZone ? `Zone ${String(meta.robotZone)}` : undefined} />
                <Field label="Picking into" value={meta.robot ? String(meta.robot) : 'No robot now'} />
                <Field label="Lines picked today" value={Number(meta.robotLines ?? 0)} />
              </Section>
            )}

            {actor && resource?.role === 'INDUCTOR' && (
              <Section title="Station">
                <Field label="Station" value={meta.station ? String(meta.station) : undefined} />
                <Field label="Last robot" value={meta.robot ? String(meta.robot) : undefined} />
                <Field label="Cartons off robots today" value={Number(meta.cartonsOff ?? 0)} />
                <Field label="Cartons onto robots today" value={Number(meta.cartonsOn ?? 0)} />
              </Section>
            )}

            {actor && resource?.role === 'PALLETIZER' && (
              <Section title="Sort lanes">
                <Field label="Cartons onto pallets today" value={Number(meta.cartonsBuilt ?? 0)} />
              </Section>
            )}

            {order && (
              <Section title="Order (OMS)">
                <Field label="Id" value={order.id} />
                <Field label="Service" value={order.service} />
                <Field label="Ship by" value={formatSiteTime(order.shipBy)} />
                <Field label="Lines" value={order.lines.length} />
                {order.lines.slice(0, 5).map((line) => (
                  <Field
                    key={line.id}
                    label={line.pickType}
                    value={`${line.qty} × ${line.sku}`}
                  />
                ))}
              </Section>
            )}

            {sku && (
              <Section title="Item master (WMS)">
                <Field label="Id" value={sku.id} />
                <Field label="Name" value={sku.name} />
                <Field label="Velocity" value={sku.velocity} />
                <Field label="Units / case" value={sku.unitsPerCase} />
                <Field label="Cases / pallet" value={sku.casesPerPallet} />
                <Field label="Stack height" value={sku.stackHeight} />
                <Field label="Pick unit" value={sku.pickUnit} />
              </Section>
            )}

            {load && (
              <Section title="Load (TMS)">
                <Field label="Id" value={load.id} />
                <Field label="Carrier" value={carrier?.name ?? load.carrier} />
                <Field label="Door" value={load.doorId} />
                <Field label="Cutoff" value={formatSiteTime(load.cutoff)} />
                <Field label="Orders" value={load.orderIds.length} />
              </Section>
            )}

            {trailer && (
              <Section title="Trailer (YMS)">
                <Field label="Id" value={trailer.id} />
                <Field label="Direction" value={trailer.direction} />
                <Field label="Carrier" value={carrier?.name ?? trailer.carrier} />
                <Field label="Appointment" value={formatSiteTime(trailer.appointment)} />
                {meta.doorId && <Field label="Door" value={String(meta.doorId)} />}
              </Section>
            )}

            {ledger.length > 0 && (
              <Section title="Handling ledger">
                {ledger.map((task) => (
                  <LedgerRow key={task.id} task={task} />
                ))}
              </Section>
            )}
          </div>
        </ScrollArea>
      </CardContent>
    </Card>
  )
}
