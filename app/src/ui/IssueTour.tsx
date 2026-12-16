import { useMemo } from 'react'
import { ChevronLeft, ChevronRight, X } from 'lucide-react'

import { Button } from '@/ui/primitives'
import type { LoadedDataset } from '../runtime/load'
import { reviewChecks } from '../runtime/findings'
import { useTwinStore } from '../store'

export function IssueTour({ dataset }: { dataset: LoadedDataset }) {
  const running = useTwinStore((s) => s.tourRunning)
  const index = useTwinStore((s) => s.tourIndex)
  const findings = useTwinStore((s) => s.tour)
  const startTour = useTwinStore((s) => s.startTour)
  const stopTour = useTwinStore((s) => s.stopTour)
  const goToFinding = useTwinStore((s) => s.goToFinding)

  const { findings: available, skipped, ran, total } = useMemo(() => reviewChecks(dataset), [dataset])
  const coverage = (
    <details className="pointer-events-auto max-w-72 rounded-md border border-border bg-card p-2 text-xs">
      <summary className="cursor-pointer">
        {total ? total + (total === 1 ? ' alert' : ' alerts') : ran ? 'No alerts from the checks run' : 'No checks available'} ·{' '}
        {skipped.length} skipped
      </summary>
      <p className="my-1">
        {ran} {ran === 1 ? 'check' : 'checks'} ran on available records across the full replay. Missing records can hide issues.
      </p>
      {skipped.map((reason) => (
        <p key={reason} className="mt-1">
          {reason}
        </p>
      ))}
    </details>
  )

  if (!running)
    return (
      <div className="pointer-events-auto flex flex-col items-end gap-1">
        {coverage}
        {available.length > 0 && (
          <Button variant="outline" size="sm" onClick={() => startTour(available)}>
            {total === 1 ? 'Review alert' : `Review ${available.length} of ${total} alerts`}
          </Button>
        )}
      </div>
    )

  const finding = findings[index]
  if (!finding) return null

  return (
    <div className="pointer-events-auto w-[26rem] rounded-lg border border-border bg-card p-3 shadow-lg">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-[11px] uppercase tracking-wide opacity-60">
            <span>
              {index + 1} of {findings.length}
            </span>
            <span>·</span>
            <span>
              {finding.kind === 'labour-wait'
                ? 'Assignment delay'
                : finding.kind === 'aisle-imbalance'
                  ? 'Pick concentration'
                  : finding.kind.replace(/-/g, ' ')}
            </span>
          </div>
          <p className="mt-0.5 text-sm leading-snug">{finding.headline}</p>
          <p className="mt-1 text-xs opacity-70">
            {finding.zone} · {new Date(finding.window[0]).toISOString()} –{' '}
            {new Date(finding.window[1]).toISOString()}
          </p>
          {finding.kind === 'aisle-imbalance' && (
            <p className="text-xs">
              Above twice the mean. Excludes unmapped picks and inactive aisles. Counts do not measure delays.
            </p>
          )}
          <details className="mt-1 text-xs">
            <summary className="cursor-pointer">Source IDs (up to 12 examples)</summary>
            <p className="max-h-24 overflow-auto break-all">{finding.evidence.join(', ')}</p>
          </details>
        </div>
        <Button variant="ghost" size="sm" className="h-7 px-2" aria-label="Close alert" onClick={stopTour}>
          <X className="h-3.5 w-3.5" />
        </Button>
      </div>

      <div className="mt-2 flex items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          className="h-7 px-2"
          aria-label="Previous alert"
          onClick={() => goToFinding(index - 1)}
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </Button>
        <Button
          variant="outline"
          size="sm"
          className="h-7 px-2"
          aria-label="Next alert"
          onClick={() => goToFinding(index + 1)}
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </Button>
        {/* Progress through the tour, not through the day — the transport bar already
            owns the day and two identical-looking bars would be read as one. */}
        <div className="ml-2 flex h-1 flex-1 gap-0.5">
          {findings.map((f, i) => (
            <span
              key={f.id}
              className="h-full flex-1 rounded-full"
              style={{
                background:
                  i === index ? 'var(--twin-worse)' : i < index ? 'var(--twin-rule)' : 'var(--twin-chip)',
              }}
            />
          ))}
        </div>
      </div>
    </div>
  )
}
