import { useMemo, useRef } from 'react'
import { dimensionReview } from '../contracts/dimensions'
import type { LayoutMeta } from '../contracts/replay'
import { Button } from './primitives'

export function DimensionReview({ layout }: { layout?: LayoutMeta }) {
  const warnings = useMemo(() => dimensionReview(layout), [layout])
  const dialog = useRef<HTMLDialogElement>(null)
  if (!warnings.length) return null
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => dialog.current?.showModal()} aria-haspopup="dialog">
        Check dimensions
      </Button>
      <dialog
        ref={dialog}
        aria-labelledby="dimension-title"
        className="m-auto max-h-[80dvh] w-[min(94vw,32rem)] overflow-auto rounded-xl border border-border bg-card p-5 text-sm text-foreground backdrop:bg-black/50"
      >
        <div className="flex items-center justify-between">
          <h2 className="font-semibold" id="dimension-title">
            Check dimensions
          </h2>
          <Button size="sm" variant="outline" onClick={() => dialog.current?.close()}>
            Close
          </Button>
        </div>
        <p className="my-3">
          Markers identify the original pick locations. Hatched space between rows stays reserved for storage. Twin estimates the shelf arrangement and container sizes. Check inventory records for actual quantities.
        </p>
        <ul className="list-disc space-y-2 pl-5">
          {warnings.slice(0, 30).map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
        {warnings.length > 30 && (
          <p>Showing 30 of {warnings.length}. Run npm run verify:bundle for the full list.</p>
        )}
      </dialog>
    </>
  )
}
