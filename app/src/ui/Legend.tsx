import { useMemo, useState } from 'react'
import { Gauge, Info, Layers, Route } from 'lucide-react'

import { formatElapsed } from '../runtime/clock'
import type { ServiceLevel } from '../contracts/replay'
import { Button, Card } from '@/ui/primitives'
import { serviceLevelsIn } from '../runtime/service-levels'
import { OVERLAYS } from '../runtime/overlays'
import { layoutSourceDescription, layoutSourceOf, reportsExactCoordinates } from '../config/layoutSource'
import { useTwinStore } from '../store'

const SERVICE_SWATCH: { service: ServiceLevel; label: string; dot: string }[] = [
  { service: 'EXPRESS', label: 'Express', dot: 'bg-[var(--twin-express)]' },
  { service: 'STANDARD', label: 'Standard', dot: 'bg-[var(--twin-standard)]' },
  { service: 'ECONOMY', label: 'Economy', dot: 'bg-[var(--twin-economy)]' },
]

interface LegendProps {
  windowStart: number
}

export function Legend({ windowStart }: LegendProps) {
  const [evidenceOpen, setEvidenceOpen] = useState(false)
  const ui = useTwinStore((s) => s.ui)
  const dataset = useTwinStore((s) => s.dataset)
  const overlay = useTwinStore((s) => s.overlay)
  const setOverlay = useTwinStore((s) => s.setOverlay)
  const services = useMemo(() => (dataset ? serviceLevelsIn(dataset) : []), [dataset])
  const overlayCapabilities = useMemo(() => {
    if (!dataset) return
    const provided = dataset.meta.presentation?.features.analysisOverlays
    const picks = dataset.events.some((e) => e.type === 'PICK_CONFIRM' && e.fromLoc)
    const paths = dataset.events.some((e) => e.payload?.path && e.payload.path.length > 1)
    const queues = dataset.events.some(
      (e) =>
        e.type === 'PICK_CONFIRM' &&
        e.fromLoc &&
        Number.isFinite(e.payload?.queueMs) &&
        (e.payload?.queueMs ?? -1) >= 0,
    )
    const modeled =
      provided?.congestion.classification === 'modeled-schematic' &&
      dataset.handling.some((row) => row.type === 'PICK' && row.handleMs > 0)
    const capability = (
      key: 'density' | 'traffic' | 'congestion',
      supported: boolean,
      reason: string,
      missing: string,
    ) =>
      supported
        ? (provided?.[key] ?? {
            supported,
            classification: dataset.meta.grounding?.[key === 'traffic' ? 'motion' : 'timestamps'] ?? 'unspecified',
            reason,
          })
        : { supported, classification: 'unavailable', reason: missing }
    return {
      density: capability('density', picks, 'Counts pick confirmations per location.', 'No mapped picks.'),
      traffic: capability(
        'traffic',
        paths,
        'Distance along supplied paths over the last replay hour.',
        'No movement paths.',
      ),
      congestion: capability(
        'congestion',
        queues || modeled,
        'Sum of supplied queue times over the last replay hour.',
        'No pick queue times.',
      ),
    }
  }, [dataset])

  const elapsed = Math.max(0, (ui?.t ?? windowStart) - windowStart)
  const units = ui?.totals.unitsHandled ?? 0

  const zones = Object.entries(ui?.zoneProductivity ?? {})
    .filter(([, value]) => value.units > 0)
    .sort((a, b) => b[1].units - a[1].units)
    .slice(0, 4)

  const travelMs = zones.reduce((sum, [, z]) => sum + z.travelMs, 0)
  const handleMs = zones.reduce((sum, [, z]) => sum + z.handleMs, 0)
  const travelShare = travelMs + handleMs > 0 ? Math.round((travelMs / (travelMs + handleMs)) * 100) : 0
  const unavailableOverlays = OVERLAYS.filter(
    (mode) => mode.id !== 'none' && overlayCapabilities?.[mode.id]?.supported === false,
  )
  const activeCapability = overlay === 'none' ? undefined : overlayCapabilities?.[overlay]
  const activeLabel = OVERLAYS.find((mode) => mode.id === overlay)?.label ?? 'Layout'

  return (
    <Card className="pointer-events-auto w-[16rem] border-border bg-card shadow-lg">
      <div className="space-y-3 p-4">
        {ui?.equipment.total ? (
          <section aria-label="Equipment status" className="space-y-1 text-xs">
            {ui.equipment.visible.map(([id, observation]) => (
              <p
                key={id}
                className={observation.state === 'faulted' ? 'text-[var(--twin-worse)]' : 'text-foreground'}
              >
                <span className="font-semibold">{id}</span> · {observation.state}
                {observation.reason ? ` · ${observation.reason}` : ''}
              </p>
            ))}
            {ui.equipment.total > ui.equipment.visible.length && (
              <p className="text-muted-foreground">
                {ui.equipment.total - ui.equipment.visible.length} more equipment states
              </p>
            )}
          </section>
        ) : null}
        {services.length > 0 && (
          <div>
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Layers className="h-3.5 w-3.5" />
              Service level
            </div>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              {SERVICE_SWATCH.filter(({ service }) => services.includes(service)).map(({ service, label, dot }) => (
                <div key={service} className="flex items-center gap-1.5">
                  <span className={`h-2.5 w-2.5 rounded-full ${dot}`} aria-hidden />
                  <span className="text-[11px] text-muted-foreground">{label}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        <div>
          <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <Gauge className="h-3.5 w-3.5" />
            Handling activity
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <div className="rounded-md border border-border bg-muted/60 px-2 py-1">
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground">Units handled</div>
              <div className="font-mono text-sm tabular-nums text-foreground">{units.toLocaleString()}</div>
            </div>
            <div className="rounded-md border border-border bg-muted/60 px-2 py-1">
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground">Elapsed</div>
              <div className="font-mono text-sm tabular-nums text-foreground">{formatElapsed(elapsed)}</div>
            </div>
          </div>

          <p className="mt-1 text-[10px] text-muted-foreground">
            Each handling step counts, including repeat touches.
          </p>
          {zones.length > 0 && (
            <div className="mt-1.5 space-y-0.5">
              {zones.map(([zone, value]) => (
                <div key={zone} className="flex justify-between font-mono text-[10px] text-muted-foreground">
                  <span>{zone}</span>
                  <span>{value.units.toLocaleString()} u</span>
                </div>
              ))}
            </div>
          )}

          {travelMs + handleMs > 0 && (
            <div className="mt-1.5 flex items-center gap-1.5 text-[10px] text-muted-foreground">
              <Route className="h-3 w-3" />
              <span>
                Shown zones · travel {travelShare}% · handle {100 - travelShare}%
              </span>
            </div>
          )}
        </div>

        {/* One row of modes rather than a stack of toggles. Two of these colour the same
            racking mesh, so they were never independent — and reading them one at a time
            is the point: density says where the work is, traffic says where the driving
            is, and the finding is usually where the two disagree. */}
        <div className="grid grid-cols-2 gap-1">
          {OVERLAYS.map((mode) => (
            <Button
              key={mode.id}
              variant={overlay === mode.id ? 'default' : 'outline'}
              size="sm"
              className="text-xs"
              onClick={() => setOverlay(mode.id)}
              disabled={mode.id !== 'none' && overlayCapabilities?.[mode.id]?.supported === false}
              aria-pressed={overlay === mode.id}
              title={
                mode.id !== 'none' && overlayCapabilities?.[mode.id]?.supported === false
                  ? (overlayCapabilities[mode.id].reason ?? `${mode.label} is unavailable for this dataset.`)
                  : mode.id === 'density' && overlayCapabilities?.density.classification === 'logical-schematic'
                    ? 'logical pick load by inferred aisle'
                    : mode.hint
              }
            >
              {mode.id === 'density' && overlayCapabilities?.density.classification === 'logical-schematic'
                ? 'Aisle load'
                : mode.label}
            </Button>
          ))}
        </div>
        {overlay === 'congestion' && activeCapability?.classification === 'modeled-schematic' && (
          <p className="text-xs">Estimated overlap · assumes one worker per aisle per 10 seconds.</p>
        )}
        <Button
          variant="ghost"
          size="sm"
          className="h-auto w-full justify-start gap-1.5 px-1 py-0.5 text-[10px] text-muted-foreground"
          onClick={() => setEvidenceOpen((open) => !open)}
          aria-expanded={evidenceOpen}
          data-guide="overlay-help"
          aria-controls="overlay-evidence"
        >
          <Info className="h-3 w-3" />
          {evidenceOpen ? 'Hide evidence' : 'Why this view?'}
        </Button>
        {evidenceOpen && (
          <section
            id="overlay-evidence"
            className="rounded-md border border-border/80 bg-muted/45 p-2 text-[10px] leading-relaxed text-muted-foreground"
          >
            <p className="font-medium text-foreground">
              {overlay === 'none' ? 'Layout evidence' : `${activeLabel} evidence`}
            </p>
            {overlay === 'none' ? (
              dataset && (
                <>
                  <p className="mt-1">
                    Source:{' '}
                    <span className="font-mono text-foreground">
                      {layoutSourceOf(dataset.meta)?.kind ?? 'unstated'}
                    </span>
                    {layoutSourceOf(dataset.meta)?.status === 'proposed' && ' · proposed'}
                  </p>
                  {dataset.meta.layout?.grounding && reportsExactCoordinates(layoutSourceOf(dataset.meta)) && (
                    <p>
                      Coordinates supplied:{' '}
                      {(dataset.meta.layout.grounding.exactLocationCoverage * 100).toFixed(1)}%
                    </p>
                  )}
                  <p className="mt-1">{layoutSourceDescription(dataset.meta)}</p>
                  <p>Estimated shelves and cartons illustrate scale. Check stock against the source ledger.</p>
                  {dataset.meta.grounding && (
                    // What each part of the replay rests on, in the bundle's own provenance words.
                    <p className="mt-1">
                      {Object.entries(dataset.meta.grounding)
                        .map(([aspect, word]) => `${aspect} ${word}`)
                        .join(' · ')}
                    </p>
                  )}
                </>
              )
            ) : activeCapability ? (
              <>
                <p className="mt-1">
                  Classification:{' '}
                  <span className="font-mono text-foreground">{activeCapability.classification}</span>
                </p>
                {activeCapability.reason && <p className="mt-1">{activeCapability.reason}</p>}
                {activeCapability.evidence && (
                  <dl className="mt-1 space-y-0.5 font-mono">
                    {Object.entries(activeCapability.evidence).map(([key, value]) => (
                      <div key={key} className="flex justify-between gap-3">
                        <dt>{key}</dt>
                        <dd className="text-foreground">
                          {typeof value === 'number' ? value.toLocaleString() : String(value)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                )}
              </>
            ) : (
              <p className="mt-1">No evidence details supplied for this overlay.</p>
            )}
          </section>
        )}
        {unavailableOverlays.length > 0 && (
          <div className="space-y-0.5 text-[10px] leading-tight text-muted-foreground">
            {unavailableOverlays.map((mode) => (
              <p key={mode.id}>
                <span className="font-medium text-foreground/80">{mode.label}:</span>{' '}
                {mode.id === 'none'
                  ? 'not supported by this dataset'
                  : (overlayCapabilities?.[mode.id]?.reason ?? 'not supported by this dataset')}
              </p>
            ))}
          </div>
        )}
      </div>
    </Card>
  )
}
