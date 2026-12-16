import { useEffect, useState } from 'react'
import { readModelPlacements } from '../contracts/asset-library'
import type { FacilityDocument } from '../contracts/warehouse'
import type { LivePickFrame } from '../scene/livePicks'
import { loadModelLibrary, type ActorModels } from '../scene/models'
import { SceneView } from '../scene/SceneView'

export default function WarehouseScene({ facility, frame, onSelect }: {
  facility: FacilityDocument
  frame: LivePickFrame
  onSelect: (face: string) => void
}) {
  const [fixtures, setFixtures] = useState<ActorModels['fixtures']>()
  const [modelError, setModelError] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [fidelity, setFidelity] = useState<'balanced' | 'simple'>(() =>
    new URLSearchParams(location.search).get('fidelity') === 'simple' ? 'simple' : 'balanced')

  useEffect(() => {
    let current = true
    setFixtures(undefined)
    setModelError(false)
    const ids = readModelPlacements(facility.meta.layout?.models).map(placement => placement.model)
    if (ids.length) {
      void loadModelLibrary('models/', ids).then(models => {
        if (current) setFixtures(models)
      }).catch(() => {
        if (current) setModelError(true)
      })
    }
    return () => { current = false }
  }, [facility])

  return (
    <div className="relative h-[72vh] min-h-[420px] overflow-hidden rounded-lg border border-border bg-background" aria-label="Warehouse viewport">
      {unavailable ? (
        <p role="alert" className="p-4 text-sm">The 3D warehouse requires WebGL 2.</p>
      ) : (
        <SceneView facility={facility} liveFrame={frame} fixtures={fixtures} fidelity={fidelity} onPickFace={onSelect}
          onUnavailable={reason => {
            if (reason === 'context-lost' && fidelity === 'balanced') setFidelity('simple')
            else setUnavailable(true)
          }} />
      )}
      {modelError && <p role="status" className="absolute inset-x-0 bottom-0 bg-card p-2 text-sm">Some facility models could not load.</p>}
    </div>
  )
}
