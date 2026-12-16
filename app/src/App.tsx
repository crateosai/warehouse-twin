import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Warehouse } from 'lucide-react'

import {savePreview} from './library/storage'
import { dataLabel, modes, replayModeOf, type Mode } from './runtime/replay-variants'
import { DimensionReview } from './ui/DimensionReview'
import { Help } from './ui/help/Help'
import { ThemeToggle } from './ui/ThemeToggle'
import { useTheme } from './ui/theme'
import { AppHeader, Badge, Button, ErrorState, LoadingState } from '@/ui/primitives'

import { useTwinBootstrap } from './bootstrap'
import { SPEEDS, type Speed } from './config/facility'
import { camerasOf } from './config/layout'
import { StaticBundleSource } from './datasource/StaticBundleSource'
import { liveMonitoringEnabled } from './config/features'
import type { DatasetSource } from './contracts/replay'
import { engine, useTwinStore, type CameraPresetId } from './store'
import { HoverTip } from './ui/HoverTip'
import { FollowCard } from './ui/FollowCard'
import { Inspector } from './ui/Inspector'
import { IssueTour } from './ui/IssueTour'
import { layoutSourceDescription, layoutSourceLabel, layoutSourceOf, reportsExactCoordinates } from './config/layoutSource'
import { CameraPicker } from './ui/CameraPicker'
import { Legend } from './ui/Legend'
import { TransportBar } from './ui/TransportBar'
import { Workbench, RunStatus } from './ui/Workbench'
import type { Result } from './ui/ScenarioStudy'
import { WavePanel } from './ui/WavePanel'

const APP_NAME = 'Warehouse'
const SceneView = lazy(() => import('./scene/SceneView').then(({ SceneView }) => ({ default: SceneView })))

/**
 * Embed parameters — `?autoplay=1&speed=60`.
 *
 * A host that frames this app as an exhibit rather than a tool needs it to start running
 * on its own: a still 3D scene is indistinguishable from a screenshot, and the demo
 * should show activity on first load. `?theme=light` is honoured by `useTheme` already.
 *
 * Only speeds the transport itself offers are accepted. A URL that could set an arbitrary
 * rate would leave the clock somewhere none of the buttons can bring it back from, and the
 * speed control would silently disagree with the clock it is supposed to describe.
 */
const EMBED = (() => {
  const params = new URLSearchParams(window.location.search)
  const requested = Number(params.get('speed'))
  return {
    autoplay: params.get('autoplay') === '1',
    /** A named camera view to open on (`?view=shipping`), for links and screenshots. */
    view: params.get('view'),
    speed: (SPEEDS as readonly number[]).includes(requested)
      ? (requested as Speed)
      : undefined,
  }
})()


function formatSourceWindow(start: number, end: number, timezone?: string): string {
  const formatter = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone || 'UTC',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  })
  return `${formatter.format(start)} – ${formatter.format(end)}`
}

function selectedDataset() {
  const dataset = new URLSearchParams(window.location.search).get('dataset') || 'amr'
  if (!/^[a-z0-9][a-z0-9-]*$/.test(dataset)) throw new Error('Invalid dataset name')
  return { source: new StaticBundleSource(dataset === 'shift' ? 'dataset' : `dataset/${dataset}`), roboticsDemo: dataset === 'amr' }
}

export default function App({ customSource,replayMode }: { customSource?: DatasetSource;replayMode?:Mode }) {
  const { theme, isDark, toggle } = useTheme()

  const [scenario, setScenario] = useState<Result>()
  const status = useTwinStore((s) => s.status)
  const error = useTwinStore((s) => s.error)
  const cameraPreset = useTwinStore((s) => s.cameraPreset)
  const focusCamera = useTwinStore((s) => s.focusCamera)
  const lastPickStock = useTwinStore((s) => s.ui?.lastPickStock)
  const lastPickLocation = useTwinStore((s) => s.ui?.lastPickLocation)
  const visibleRobots = useTwinStore((s) => s.ui?.visibleRobots ?? 0)
  const datasetSelection = useMemo(() => {
    try {
      return { ...selectedDataset(), error: undefined }
    } catch (error) {
      return {
        source: undefined,
        roboticsDemo: false,
        error: error instanceof Error ? error.message : String(error),
      }
    }
  }, [])
  const [graphicsAvailable] = useState(() => {
    try {
      const context = document.createElement('canvas').getContext('webgl2')
      context?.getExtension('WEBGL_lose_context')?.loseContext()
      return Boolean(context)
    }
    catch { return false }
  })
  const [fidelity, setFidelity] = useState<'balanced' | 'simple'>(
    new URLSearchParams(window.location.search).get('fidelity') === 'simple' ? 'simple' : 'balanced',
  )
  const cameraMemory = useRef<{ position: [number, number, number]; target: [number, number, number] } | null>(null)
  const [renderError, setRenderError] = useState<string | null>(
    graphicsAvailable ? null : 'This browser does not provide WebGL 2, which the 3D warehouse requires.',
  )
  const { dataset, models, modelError } = useTwinBootstrap(
    customSource ?? datasetSelection.source,
    customSource ? undefined : datasetSelection.error,
    graphicsAvailable,
  )
  const [qualityOpen, setQualityOpen] = useState(false)

  // -- embed ------------------------------------------------------------------------------

  useEffect(() => {
    // Only once the dataset has landed: playing an engine with no bundle does nothing and
    // leaves the transport claiming it is running.
    if (!dataset) return
    if (EMBED.speed) engine.setSpeed(EMBED.speed)
    if (EMBED.autoplay) engine.play()
    const initialView = customSource ? 'overview' : EMBED.view ?? (datasetSelection.roboticsDemo ? 'robots' : undefined)
    if (initialView && camerasOf(engine.data).some((preset) => preset.id === initialView)) focusCamera(initialView as CameraPresetId)
  }, [customSource, dataset, datasetSelection.roboticsDemo, focusCamera])

  // -- render ----------------------------------------------------------------------------

  if (status === 'error' || renderError || modelError) {
    return (
      <div className={theme}>
        <a href="./" className="fixed right-4 top-4 z-20 text-sm underline">Home</a>
        <ErrorState
          appName={APP_NAME}
          icon={<Warehouse className="h-8 w-8" />}
          title={renderError ? '3D graphics unavailable' : 'Could not load the twin'}
          description={renderError ?? modelError ?? error ?? 'The dataset bundle failed to load.'}
        />
      </div>
    )
  }

  if (status === 'loading' || !dataset || !models) {
    return (
      <div className={theme}>
        <LoadingState appName={APP_NAME} icon={<Warehouse className="h-8 w-8" />} />
      </div>
    )
  }

  const { meta, waveMarkers } = dataset
  const waveLifecycleSupported =
    meta.presentation?.features.waveLifecycle.supported ?? waveMarkers.length > 0
  const focusFeature = meta.presentation?.features.focusWindow
  const focusEnabled = focusFeature?.supported ?? meta.focusEnd > meta.focusStart
  const carriedLayoutLabel = layoutSourceLabel(meta)
  const cameraPresets = camerasOf(dataset)
  const savedId = customSource && new URLSearchParams(window.location.search).get('replay')

  return (
    <div className={theme}>
      <main className="relative h-screen w-full overflow-hidden bg-background text-foreground">
        <Suspense fallback={<div className="h-full w-full bg-background" />}>
          <SceneView
            dataset={dataset}
            models={models}
            study={scenario?.run}
            onPreview={savedId ? (canvas, mode) => savePreview(savedId, canvas, mode) : undefined}
            cameraMemory={cameraMemory}
            fidelity={fidelity}
            autoFallback={fidelity === 'balanced'}
            onUnavailable={(reason) => {
              if (reason === 'slow' || (reason === 'context-lost' && fidelity === 'balanced')) {
                setFidelity('simple')
              } else {
                setRenderError('This browser could not create a working WebGL 2 scene.')
              }
            }}
          />
        </Suspense>

        {/* Header floats over the canvas so the building keeps the full viewport. */}
        <div className="pointer-events-none absolute inset-x-0 top-0 z-20 p-3">
          <div className="pointer-events-auto rounded-lg border border-border bg-card px-3 shadow-lg">
            <AppHeader
              icon={<a data-guide="main-menu" href="./" className="inline-flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2 text-sm font-medium hover:bg-muted focus-visible:outline">
                <ArrowLeft size={16} aria-hidden /> Main menu
              </a>}
              title={customSource ? dataset.master.facility.name : APP_NAME}
              subtitle={
                <span className="hidden font-mono text-xs text-muted-foreground xl:inline">
                  {meta.seed === undefined
                    ? `${meta.source?.label} · ${meta.source?.timezone ?? 'site time'} · Clock UTC`
                    : `${dataset.master.facility.name} · seed ${meta.seed} · ${meta.routingStrategy}`}
                </span>
              }
              className="viewer-header mb-0 border-0 py-2"
              actions={
                <>
                  <Badge title={meta.presentation?.features.physicalMotion?.reason}>
                    {dataLabel(meta)} · {modes[replayMode ?? replayModeOf(meta)]}
                  </Badge>
                  {carriedLayoutLabel && (
                    <Badge
                      variant="outline"
                      title={layoutSourceDescription(meta)}
                    >
                      {carriedLayoutLabel}
                    </Badge>
                  )}
                  {meta.quality?.status === 'degraded' && (
                    <Badge
                      variant="destructive"
                      className="cursor-pointer"
                      title={`${meta.quality.summary} (${meta.quality.issueCount} disclosed issues)`}
                      role="button"
                      tabIndex={0}
                      aria-expanded={qualityOpen}
                      aria-controls="import-quality-summary"
                      onClick={() => setQualityOpen((open) => !open)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          setQualityOpen((open) => !open)
                        }
                      }}
                    >
                      Degraded
                    </Badge>
                  )}
                  <DimensionReview layout={meta.layout} />
                  <CameraPicker presets={cameraPresets} />
                  <div className={cameraPresets.length > 6 ? 'hidden items-center gap-2 2xl:flex' : 'hidden items-center gap-2 xl:flex'}>
                    {cameraPresets.map((preset) => (
                      <Button
                        data-guide="camera" key={preset.id}
                        variant={cameraPreset === preset.id ? 'default' : 'outline'}
                        size="sm"
                        className="text-xs"
                        onClick={() => focusCamera(preset.id)}
                        aria-pressed={cameraPreset === preset.id}
                      >
                        {preset.label}
                      </Button>
                    ))}
                  </div>
                  <Workbench key={JSON.stringify([dataset.master.facility.id, dataset.meta.layoutHash, dataset.meta.windowStart, dataset.meta.windowEnd])} dataset={dataset} select={setScenario}/>
                  {liveMonitoringEnabled && <a className="whitespace-nowrap text-xs underline" href="?live">Live picks</a>}
                  {Boolean(meta.layout?.amrModule) && cameraPresets.some(camera => camera.id === 'robots') && (
                    <output aria-label="Visible robots" className="text-xs">Robots: {visibleRobots}</output>
                  )}
                  <Help screen="viewer" mode={dataLabel(meta) + " · " + modes[replayMode ?? replayModeOf(meta)]} onOpen={() => engine.pause()} />
                  <ThemeToggle isDark={isDark} toggle={toggle} />
                </>
              }
            />
          </div>
          {scenario && <RunStatus update={setScenario} result={scenario} clear={() => setScenario(undefined)}/>}
        </div>
        {qualityOpen && meta.quality && (
          <section
            id="import-quality-summary"
            role="dialog"
            aria-label="Imported dataset quality summary"
            className="pointer-events-auto absolute right-3 top-20 z-20 w-[min(28rem,calc(100vw-1.5rem))] rounded-lg border border-border bg-card p-4 text-sm shadow-xl"
          >
            <div className="mb-2 flex items-start justify-between gap-4">
              <div>
                <h2 className="font-semibold text-foreground">Imported data quality</h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  {meta.source?.label} · {meta.source?.timezone ?? 'UTC'}
                </p>
              </div>
              <Button variant="outline" size="sm" onClick={() => setQualityOpen(false)}>
                Close
              </Button>
            </div>
            <p className="text-muted-foreground">{meta.quality.summary}</p>
            {carriedLayoutLabel && (
              <p className="mt-2 text-xs text-muted-foreground">
                Layout: {carriedLayoutLabel}
                {meta.layout?.grounding && reportsExactCoordinates(layoutSourceOf(meta))
                  ? ` · ${(meta.layout.grounding.exactLocationCoverage * 100).toFixed(1)}% locations with supplied coordinates`
                  : ''}
                <span className="block">{layoutSourceDescription(meta)}</span>
              </p>
            )}
            <p className="mt-2 font-mono text-[11px] text-muted-foreground">
              {formatSourceWindow(meta.windowStart, meta.windowEnd, meta.source?.timezone)}
            </p>
            <dl className="mt-3 grid gap-2">
              {(meta.quality.highlights ?? []).map((highlight) => (
                <div key={highlight.code} className="flex items-baseline justify-between gap-4 border-t border-border/70 pt-2">
                  <dt className="text-muted-foreground">{highlight.label}</dt>
                  <dd className="text-right font-mono text-xs text-foreground">{highlight.value}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-3 text-[11px] text-muted-foreground">
              {meta.quality.issueCount} disclosed issues · full local report: {meta.quality.report ?? 'not provided'}
            </p>
          </section>
        )}

        {/* Left column: handling activity, then waves, hung from the top. It was
            bottom-aligned to hug the transport bar, which is also how it ended up touching
            it; top-aligned, the column reads down from the header and accumulating waves
            clip at the column's bottom edge instead of crowding the transport. Hidden
            below md: these are desktop-width cards, and on a portrait phone they bury the
            scene. A phone viewer gets the building and the transport; the readouts need a
            desktop. */}
        <div className="pointer-events-none absolute bottom-32 left-3 top-24 z-10 hidden flex-col justify-start gap-2 overflow-hidden md:flex">
          <Legend windowStart={meta.windowStart} />
          {waveLifecycleSupported && <WavePanel />}
        </div>


        {/* Right column: the pinned record. Hidden below md for the same reason. */}
                <div className="pointer-events-none absolute bottom-32 right-3 top-24 z-10 hidden flex-col items-end justify-between gap-2 md:flex">
          <Inspector dataset={dataset} />
          <IssueTour dataset={dataset} />
        </div>


        {/* Full-bleed and inert: the card inside is absolutely positioned by the scene,
            which projects the followed actor into screen space. */}
        <div className="pointer-events-none absolute inset-0 z-20 overflow-hidden">
          <FollowCard />
        </div>


        {/* Transport spans the foot of the viewport. */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 flex justify-center p-3">
          <div className="w-full max-w-5xl">
            {lastPickLocation && (
              <output aria-label="Last pick location" className="mb-2 block w-fit rounded-md border border-border bg-card px-2 py-1 font-mono text-xs">
                <span>Last pick: {lastPickLocation}</span>
                {lastPickStock && <span> · {lastPickStock}</span>}
              </output>
            )}
            <TransportBar
              windowStart={meta.windowStart}
              windowEnd={meta.windowEnd}
              focusStart={meta.focusStart}
              focusEnd={meta.focusEnd}
              waveMarkers={waveMarkers}
              focusEnabled={focusEnabled}
              focusLabel={focusFeature?.label ?? 'start of surge window'}
            />
          </div>
        </div>

        <HoverTip dataset={dataset} />
      </main>
    </div>
  )
}
