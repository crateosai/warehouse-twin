/**
 * Load the bundle and the actor models — what any layer needs before it can draw.
 *
 * This was inline in `App.tsx` until comparison became its own entry. Two pages both need
 * a loaded twin, and the load was the one part of `App.tsx` that was never about the
 * single-run view: the core gets a layer something to draw, the layer decides what to draw
 * with it.
 *
 * The engine is a module singleton, so this hook owns its lifecycle for the page — connect
 * on mount, dispose on unmount. A layer that needs a *second* run (comparison does)
 * constructs its own `TwinEngine`; the singleton is the primary one.
 */

import { useEffect, useMemo, useState } from 'react'

import { StaticBundleSource } from './datasource/StaticBundleSource'
import { readModelPlacements } from './contracts/asset-library'
import type { DatasetSource } from './contracts/replay'
import type { LoadedDataset } from './runtime/load'
import type { ActorModels } from './scene/models'
import { connectEngine, engine, twinState } from './store'

export interface TwinBootstrap {
  dataset?: LoadedDataset
  models?: ActorModels
  /**
   * Model loading fails separately from the dataset and is not fatal: the scene can draw
   * the building without its actors, which is worth more than an error page.
   */
  modelError?: string
}

export function useTwinBootstrap(
  source?: DatasetSource,
  sourceError?: string,
  loadModels = true,
): TwinBootstrap {
  const [dataset, setDataset] = useState<LoadedDataset | undefined>()
  const [models, setModels] = useState<ActorModels | undefined>()
  const [modelError, setModelError] = useState<string | undefined>()
  const bundleSource = useMemo(() => source ?? new StaticBundleSource(), [source])

  useEffect(() => {
    const disconnect = connectEngine()
    let cancelled = false
    setDataset(undefined)

    if (sourceError) {
      twinState().setStatus('error', sourceError)
      return () => {
        cancelled = true
        disconnect()
        engine.dispose()
      }
    }

    engine
      .load(bundleSource)
      .then((loaded) => {
        if (cancelled) return
        setDataset(loaded)
        twinState().setDataset(loaded)
      })
      .catch(() => {
        // The engine already published the error; callers render it from store status.
      })

    return () => {
      cancelled = true
      disconnect()
      engine.dispose()
    }
  }, [bundleSource, sourceError])

  useEffect(() => {
    if (!loadModels || !dataset) return
    let cancelled = false
    setModels(undefined)
    setModelError(undefined)
    // A browser without WebGL 2 cannot draw either 3D fidelity setting, so it does not
    // download or flatten GLB assets before showing the compatibility message.
    const usesRobot = Object.values(dataset.master.resources).some(resource => resource.equipment === 'AMR') ||
      dataset.events.some(event => event.type.startsWith('AMR_') || event.payload?.kind === 'AMR')
    import('@/scene/models').then(({ loadActorModels }) =>
      loadActorModels(undefined, readModelPlacements(dataset.meta.layout?.models).map(placement => placement.model), usesRobot))
      .then((loaded) => {
        if (!cancelled) setModels(loaded)
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setModelError(error instanceof Error ? error.message : String(error))
        }
      })

    return () => {
      cancelled = true
    }
  }, [dataset, loadModels])

  return { dataset, models, modelError }
}
