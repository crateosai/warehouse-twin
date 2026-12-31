/**
 * Wave panel — planned vs picked vs packed vs ready, split by service level.
 *
 * This is what makes the surge legible. Every number comes from `WorldState.waves`, which
 * is produced by the same fold that drives the animation, so the panel cannot disagree
 * with what is on screen.
 */

import { formatClockLabel } from '../runtime/clock'
import type { ServiceLevel, WaveStat } from '../contracts/replay'
import { Card, CardContent, CardHeader, CardTitle } from '@/ui/primitives'
import { useTwinStore } from '../store'

const SERVICE_STYLE: Record<ServiceLevel, { label: string; bar: string; dot: string }> = {
  EXPRESS: { label: 'Express', bar: 'bg-[var(--twin-express)]', dot: 'bg-[var(--twin-express)]' },
  STANDARD: { label: 'Standard', bar: 'bg-[var(--twin-standard)]', dot: 'bg-[var(--twin-standard)]' },
  ECONOMY: { label: 'Economy', bar: 'bg-[var(--twin-economy)]', dot: 'bg-[var(--twin-economy)]' },
}

const SERVICES: ServiceLevel[] = ['EXPRESS', 'STANDARD', 'ECONOMY']

function pct(done: number, planned: number): number {
  if (planned <= 0) return 0
  return Math.min(100, (done / planned) * 100)
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-md border border-border bg-muted/60 px-2 py-1.5">
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className="font-mono text-sm tabular-nums text-foreground">{value.toLocaleString()}</div>
    </div>
  )
}

function WaveRow({ wave, active }: { wave: WaveStat; active: boolean }) {
  return (
    <div
      className={
        'rounded-md border px-2.5 py-2 ' +
        (active ? 'border-primary/60 bg-primary/5' : 'border-border bg-card')
      }
    >
      <div className="flex items-baseline justify-between">
        <span className="font-medium text-foreground">{wave.id}</span>
        <span className="font-mono text-[11px] text-muted-foreground">
          {formatClockLabel(wave.releasedAt)}
        </span>
      </div>

      <div className="mt-1.5 space-y-1">
        {SERVICES.map((service) => {
          const stat = wave.byService[service]
          if (!stat || stat.planned === 0) return null
          const style = SERVICE_STYLE[service]
          return (
            <div key={service} className="flex items-center gap-2">
              <span className={`h-2 w-2 shrink-0 rounded-full ${style.dot}`} aria-hidden />
              <span className="w-16 shrink-0 text-[11px] text-muted-foreground">{style.label}</span>
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                <div
                  className={`h-full rounded-full ${style.bar}`}
                  style={{ width: `${pct(stat.done, stat.planned)}%` }}
                />
              </div>
              <span className="w-16 shrink-0 text-right font-mono text-[11px] tabular-nums text-muted-foreground">
                {stat.done}/{stat.planned}
              </span>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export function WavePanel() {
  const ui = useTwinStore((s) => s.ui)
  const waves = ui?.waves ?? []

  // Newest first, and only a few: the wave in flight is the one worth watching, and the
  // panel has to fit beside the canvas however many waves the day has released.
  const recent = [...waves].reverse().slice(0, 3)
  const totals = waves.reduce(
    (acc, w) => ({
      planned: acc.planned + w.planned,
      picked: acc.picked + w.picked,
      packed: acc.packed + w.packed,
      shipped: acc.shipped + w.shipped,
    }),
    { planned: 0, picked: 0, packed: 0, shipped: 0 },
  )

  return (
    <Card className="pointer-events-auto flex min-h-0 w-[22rem] flex-col border-border bg-card shadow-lg">
      <CardHeader className="pb-2">
        <CardTitle className="text-sm">Waves</CardTitle>
      </CardHeader>
      <CardContent className="min-h-0 space-y-2.5 overflow-y-auto">
        <div className="grid grid-cols-4 gap-1.5">
          <Stat label="Planned" value={totals.planned} />
          <Stat label="Picked" value={totals.picked} />
          <Stat label="Packed" value={totals.packed} />
          <Stat label="Shipped" value={totals.shipped} />
        </div>

        {recent.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No wave released yet — play or scrub forward to the first release.
          </p>
        ) : (
          <div className="space-y-1.5">
            {recent.map((wave, index) => (
              <WaveRow key={wave.id} wave={wave} active={index === 0} />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
