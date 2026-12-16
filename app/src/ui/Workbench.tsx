import { useEffect, useMemo, useRef, useState } from 'react'
import { engine, useTwinStore } from '../store'
import type { LoadedDataset } from '../runtime/load'
import { bindStudy, type StudyModule } from '../runtime/studies/definition'
import { studies } from './study-library'
import { handoffPorts, handoffProblem, type Handoff } from '../runtime/handoffs'
import { ScenarioStudy, type Result } from './ScenarioStudy'
import { connect, type Installation } from '../runtime/studies/sdk'
import { LineEditor } from './LineEditor'
import { Button } from './primitives'

function Compose({ dataset }: { dataset: LoadedDataset }) {
  const { inputs, outputs } = useMemo(() => handoffPorts(dataset), [dataset])
  const [source, setSource] = useState(0)
  const [target, setTarget] = useState(0)
  const [links, setLinks] = useState<Handoff[]>([])
  if (!inputs.length) return <p>No material transfers with known endpoints in this replay.</p>
  const link = { output: outputs[source], input: inputs[target] }
  const problem = handoffProblem(link, links)
  function download() {
    const draft = {
      version: 1,
      facility: dataset.master.facility.id,
      layoutHash: dataset.meta.layoutHash,
      handoffs: links,
    }
    const url = URL.createObjectURL(new Blob([JSON.stringify(draft, null, 2)], { type: 'application/json' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'handoffs.json'
    anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return (
    <section className="study-editor grid gap-4">
      <p>Facility handoff draft · Export only. These links do not change the simulation line.</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <label>
          Output
          <select
            className="fui-select"
            value={source}
            onChange={(event) => setSource(Number(event.target.value))}
          >
            {outputs.map((port, i) => (
              <option key={i} value={i}>
                {port.location} · {port.load} out
              </option>
            ))}
          </select>
        </label>
        <label>
          Input
          <select
            className="fui-select"
            value={target}
            onChange={(event) => setTarget(Number(event.target.value))}
          >
            {inputs.map((port, i) => (
              <option key={i} value={i}>
                {port.location} · {port.load} in
              </option>
            ))}
          </select>
        </label>
      </div>
      <p role="status">{problem ?? 'Compatible load types'}</p>
      <div>
        <Button disabled={!!problem} onClick={() => setLinks([...links, link])}>
          Connect handoff
        </Button>
      </div>
      {links.map((item, i) => (
        <div key={i} className="flex items-center justify-between border-t border-border pt-2">
          {item.output.location} → {item.input.location} · {item.input.load}
          <Button size="sm" variant="outline" onClick={() => setLinks(links.filter((entry) => entry !== item))}>
            Remove
          </Button>
        </div>
      ))}
      {!!links.length && (
        <div>
          <Button variant="outline" onClick={download}>
            Export draft
          </Button>
        </div>
      )}
    </section>
  )
}

export function RunStatus({
  result,
  clear,
  update,
}: {
  result: Result
  clear: () => void
  update: (result: Result) => void
}) {
  const time = useTwinStore((state) => state.ui?.t)
  const frame = result.run.at(time ?? engine.t, result.run.overlay)
  return (
    <div className="pointer-events-auto mx-auto mt-2 flex max-h-[45dvh] w-fit max-w-[95%] flex-wrap items-center gap-2 overflow-auto rounded-xl border border-border bg-card p-3 text-xs shadow-lg md:fixed md:right-3 md:top-36 md:max-h-[55dvh] md:w-72">
      <div>
        <strong>
          Simulated {result.title} · {result.scenario.name}
        </strong>
        <p className="my-1">{frame.summary}</p>
        <p className="text-muted-foreground">Warehouse movement and base overlays use the source replay.</p>
        {!!frame.inspection?.length && (
          <details className="my-2 max-h-48 overflow-auto">
            <summary className="cursor-pointer font-medium">Inspect simulation</summary>
            <label className="my-2 flex items-center gap-2">
              <input
                type="checkbox"
                checked={!!result.run.hideActors}
                onChange={(event) =>
                  update({ ...result, run: { ...result.run, hideActors: event.target.checked } })
                }
              />
              Hide baseline actors
            </label>
            {frame.inspection.map((panel) => (
              <section className="mt-2" key={panel.title}>
                <strong>{panel.title}</strong>
                <dl>
                  {Object.entries(panel.rows).map(([key, value]) => (
                    <div className="flex justify-between gap-3" key={key}>
                      <dt>{key}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                </dl>
              </section>
            ))}
          </details>
        )}
        {!!result.run.overlays?.length && (
          <label className="mt-1 block">
            Simulation overlay
            <select
              className="mt-1 block w-full min-w-0 rounded-md border border-border bg-card p-1"
              value={result.run.overlay ?? ''}
              onChange={(e) => update({ ...result, run: { ...result.run, overlay: e.target.value } })}
            >
              <option value="">None</option>
              {result.run.overlays.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
        )}
        {result.run.firstActivity !== undefined && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              engine.pause()
              engine.seek(result.run.firstActivity!)
            }}
          >
            First activity
          </Button>
        )}
      </div>
      <Button variant="outline" size="sm" onClick={clear}>
        Exit scenario
      </Button>
    </div>
  )
}

export function Workbench({ dataset, select }: { dataset: LoadedDataset; select: (result?: Result) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [mode, setMode] = useState<'Compose' | 'What-if'>()
  const [choice, setChoice] = useState<{ module: StudyModule; placement: string }>()
  const active = !!mode
  const library = useMemo(
    () => (active ? studies.map((module) => ({ module, placements: module.placements(dataset) })) : []),
    [active, dataset],
  )
  const selected =
    library.find((item) => item.module === choice?.module) ?? library.find((item) => item.placements.length)
  const [tail, setTail] = useState<Installation[]>([])
  const source = selected?.module
  const module = useMemo(() => source && connect(source, tail), [source, tail])
  const placement = choice?.placement ?? selected?.placements[0]
  const [sessions, setSessions] = useState<{ module: StudyModule; placement: string }[]>([])
  useEffect(() => {
    if (mode === 'What-if' && module && placement)
      setSessions((prev) =>
        prev.some((s) => s.module.id === module.id && s.placement === placement)
          ? prev
          : [...prev, { module, placement }],
      )
  }, [mode, module, placement])
  function open(next: 'Compose' | 'What-if') {
    engine.pause()
    setMode(next)
    dialog.current?.showModal()
  }
  return (
    <>
      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" data-guide="compose" onClick={() => open('Compose')}>
          Compose
        </Button>
        <Button variant="outline" size="sm" data-guide="compare" onClick={() => open('What-if')}>
          What-if
        </Button>
      </div>
      <dialog
        ref={dialog}
        aria-labelledby="workbench-title"
        className="workbench m-auto max-h-[90dvh] w-[min(94vw,64rem)] overflow-auto rounded-2xl border border-border bg-background p-5 text-sm text-foreground shadow-xl backdrop:bg-black/50"
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h2 id="workbench-title" className="text-xl font-semibold">
              {mode === 'Compose' ? 'Compose handoffs' : 'Simulated component comparison'}
            </h2>
            <p className="text-xs text-muted-foreground">
              {dataset.master.facility.name} · {dataset.meta.layoutHash.slice(0, 20)} ·{' '}
              {new Date(dataset.meta.windowStart).toISOString().slice(0, 16).replace('T', ' ')} UTC ·{' '}
              {((dataset.meta.windowEnd - dataset.meta.windowStart) / 3600000).toFixed(1)} h
            </p>
          </div>
          <Button variant="outline" size="sm" className="shrink-0" onClick={() => dialog.current?.close()}>
            Back to 3D
          </Button>
        </div>
        {source && placement && (
          <section className="study-editor mb-4 grid gap-2 sm:grid-cols-2">
            <label>
              Component library
              <select
                className="fui-select"
                value={source.id}
                onChange={(e) => {
                  const item = library.find((item) => item.module.id === e.target.value)!
                  setTail([])
                  setChoice({ module: item.module, placement: item.placements[0] })
                  select()
                }}
              >
                {library.map((item) => (
                  <option key={item.module.id} value={item.module.id} disabled={!item.placements.length}>
                    {item.module.title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Placement
              <select
                className="fui-select"
                value={placement}
                onChange={(e) => {
                  setTail([])
                  setChoice({ module: source, placement: e.target.value })
                  select()
                }}
              >
                {selected?.placements.map((id) => (
                  <option key={id}>{id}</option>
                ))}
              </select>
            </label>
            <p>
              {source.title} v{source.version} · {source.ports.input} →{' '}
              {source.ports.operation && source.ports.operation + ' → '}
              {source.ports.output}
            </p>
            {mode === 'Compose' && <Button onClick={() => setMode('What-if')}>Configure scenarios</Button>}
          </section>
        )}
        {source?.machine && placement && mode === 'Compose' && (
          <LineEditor
            dataset={dataset}
            source={{ machine: source.machine, placement }}
            tail={tail}
            onChange={(next) => {
              setTail(next)
              select()
            }}
          />
        )}
        <div hidden={mode !== 'Compose'}>{mode && <Compose dataset={dataset} />}</div>
        {mode === 'What-if' && module && (
          <p>Only the selected components change. The rest of the warehouse follows the baseline replay.</p>
        )}
        {mode === 'What-if' && !module && <p>No compatible component workloads in this replay.</p>}
        {sessions.map((session) => (
          <div
            key={JSON.stringify([session.module.id, session.placement])}
            hidden={mode !== 'What-if' || session.module.id !== module?.id || session.placement !== placement}
          >
            <StudySession
              {...session}
              dataset={dataset}
              invalidate={() => select()}
              view={(result) => {
                select(result)
                dialog.current?.close()
              }}
            />
          </div>
        ))}
      </dialog>
    </>
  )
}

function StudySession({
  module,
  placement,
  dataset,
  ...props
}: {
  module: StudyModule
  placement: string
  dataset: LoadedDataset
  invalidate: () => void
  view: (result: Result) => void
}) {
  const study = useMemo(() => bindStudy(module, dataset, placement), [module, dataset, placement])
  return <ScenarioStudy study={study} title={module.title.toLowerCase()} {...props} />
}
