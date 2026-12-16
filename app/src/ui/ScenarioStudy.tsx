import { useState } from 'react'
import type { Study, Scenario, StudyRun, Field } from '../runtime/studies/definition'
import { Button, Card } from './primitives'

export interface Result {
  title: string
  scenario: Scenario
  run: StudyRun
}

function changed(scenario: Scenario, base: Scenario, fields: Field[]) {
  return fields.filter((f) => scenario.settings[f.key] !== base.settings[f.key])
}
function changes(scenario: Scenario, base: Scenario, fields: Field[]) {
  return (
    changed(scenario, base, fields)
      .map((f) => f.label + ' · ' + base.settings[f.key] + ' → ' + scenario.settings[f.key] + ' ' + f.unit)
      .join(' · ') || 'Baseline settings'
  )
}
function describe(s: Scenario, fields: Field[]) {
  return fields
    .map((f) => (f.label.includes(' · ') ? f.label + ' ' + s.settings[f.key] : s.settings[f.key] + ' ' + f.unit))
    .join(' · ')
}

function ScenarioEditor({
  existing,
  source,
  scenarios,
  fields,
  save,
  cancel,
}: {
  existing?: Scenario
  source: Scenario
  scenarios: Scenario[]
  fields: Field[]
  save: (scenario: Scenario) => void
  cancel: () => void
}) {
  function suggest(from: Scenario) {
    if (from === scenarios[0]) return ''
    let suffix = ' copy'
    for (let n = 2; scenarios.some((s) => s.name === from.name.slice(0, 64 - suffix.length) + suffix); n++)
      suffix = ' copy ' + n
    return from.name.slice(0, 64 - suffix.length) + suffix
  }
  const [start, setStart] = useState(source)
  const [draft, setDraft] = useState({ ...source, name: existing?.name ?? suggest(source) })
  const name = draft.name.trim()
  const taken = scenarios.some((s) => s !== existing && s.name.toLowerCase() === name.toLowerCase())
  return (
    <form
      className="study-editor grid gap-4 rounded-xl border border-border bg-muted p-4"
      onSubmit={(event) => {
        event.preventDefault()
        if (name && !taken) save({ ...draft, name })
      }}
    >
      <h3 className="font-semibold">
        {existing ? 'Edit scenario' : start === scenarios[0] ? 'Add scenario' : 'Duplicate scenario'}
      </h3>
      <div className="grid gap-3 sm:grid-cols-2">
        {!existing && (
          <label>
            Start from
            <select
              className="fui-select"
              value={scenarios.indexOf(start)}
              onChange={(event) => {
                const next = scenarios[Number(event.target.value)]
                setDraft({ ...next, name: !name || draft.name === suggest(start) ? suggest(next) : draft.name })
                setStart(next)
              }}
            >
              {scenarios.map((s, i) => (
                <option key={s.name} value={i}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Scenario name
          <input
            className="fui-input"
            autoFocus
            required
            maxLength={64}
            value={draft.name}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          />
        </label>
        {fields.map(({ key, label, min, max, step, select }) => {
          const value = draft.settings[key]
          const update = (next: number) => setDraft({ ...draft, settings: { ...draft.settings, [key]: next } })
          return (
            <label key={key}>
              {label}
              {select ? (
                <select className="fui-select" value={value} onChange={(e) => update(Number(e.target.value))}>
                  {Array.from({ length: Math.round((max - min) / step) + 1 }, (_, i) => (
                    <option key={i}>{min + i * step}</option>
                  ))}
                </select>
              ) : (
                <input
                  className="fui-input"
                  type="number"
                  required
                  min={min}
                  max={max}
                  step={step}
                  value={Number.isNaN(value) ? '' : value}
                  onChange={(e) => update(e.target.valueAsNumber)}
                />
              )}
            </label>
          )
        })}
      </div>
      {taken && <p role="alert">Choose a unique scenario name.</p>}
      <p className="text-xs text-muted-foreground">
        Compared with baseline · {changes(draft, scenarios[0], fields)}
      </p>
      <div className="flex gap-2">
        <Button type="submit" disabled={!name || taken}>
          {existing ? 'Save changes' : start === scenarios[0] ? 'Save scenario' : 'Save copy'}
        </Button>
        <Button variant="outline" onClick={cancel}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

function Comparison({
  results,
  view,
  study,
}: {
  results: Result[]
  view: (result: Result) => void
  study: Study
}) {
  const { fields, measures } = study
  const baseline = results[0]
  return (
    <section>
      <h3 className="mb-2 font-semibold">Simulated results · Difference from baseline</h3>
      <div className="overflow-auto rounded-xl border border-border">
        <table
          className="fui-table w-full text-left text-sm tabular-nums"
          aria-label={'Simulated ' + baseline.title + ' results'}
        >
          <thead className="bg-muted">
            <tr>
              <th>Measure</th>
              {results.map(({ scenario }) => (
                <th key={scenario.name}>{scenario.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th>Configuration</th>
              {results.map(({ scenario }) => (
                <td key={scenario.name}>
                  {describe(scenario, fields)}
                  {changed(scenario, baseline.scenario, fields).length > 1 && (
                    <small className="block">Combined effect</small>
                  )}
                </td>
              ))}
            </tr>
            {measures.map(([key, label, unit]) => (
              <tr key={key}>
                <th>{label}</th>
                {results.map(({ scenario, run }) => {
                  const value = run.metrics[key]
                  const reference = baseline.run.metrics[key]
                  const delta =
                    value !== null && reference !== null ? Number((value - reference).toFixed(unit ? 1 : 0)) : null
                  return (
                    <td key={scenario.name}>
                      {value === null ? 'No completions' : value.toFixed(unit ? 1 : 0) + unit}
                      {scenario !== baseline.scenario && delta !== null && (
                        <small className="block text-muted-foreground">
                          {delta > 0 ? '+' : ''}
                          {delta}
                          {unit}
                        </small>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
            <tr>
              <th>3D replay</th>
              {results.map((result) => (
                <td key={result.scenario.name}>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label={'View replay for ' + result.scenario.name}
                    onClick={() => view(result)}
                  >
                    View replay
                  </Button>
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function ScenarioStudy({
  study,
  title,
  view,
  invalidate,
}: {
  study: Study
  title: string
  view: (result: Result) => void
  invalidate: () => void
}) {
  const { fields } = study
  const [base] = useState<Scenario>({ name: 'Baseline', settings: study.baseline })
  const [variants, setVariants] = useState<Scenario[]>(study.examples)
  const [editor, setEditor] = useState<{ source: Scenario; existing?: Scenario }>()
  const [results, setResults] = useState<Result[]>([])
  function update(next: Scenario[]) {
    setVariants(next)
    setEditor(undefined)
    setResults([])
    invalidate()
  }
  return (
    <div className="grid min-w-0 grid-cols-1 gap-3">
      <div>
        <h3 className="font-semibold">Pinned baseline · {study.workload}</h3>
        <p className="text-muted-foreground">{describe(base, fields)}</p>
        <details className="mt-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer">Model and assumptions</summary>
          <p className="mt-2">{study.assumptions}</p>
        </details>
      </div>
      {editor ? (
        <ScenarioEditor
          {...editor}
          scenarios={[base, ...variants]}
          fields={fields}
          cancel={() => setEditor(undefined)}
          save={(draft) =>
            update(
              editor.existing ? variants.map((s) => (s === editor.existing ? draft : s)) : [...variants, draft],
            )
          }
        />
      ) : (
        <>
          <div className="flex items-center justify-between">
            <h3 className="font-semibold">Scenarios</h3>
            <Button variant="outline" size="sm" onClick={() => setEditor({ source: base })}>
              + Add scenario
            </Button>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {variants.map((s) => (
              <Card className="flex min-w-0 flex-col gap-2 p-3" key={s.name}>
                <strong className="break-words">{s.name}</strong>
                <p className="grow text-xs text-muted-foreground">{changes(s, base, fields)}</p>
                <div className="flex flex-wrap gap-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={'Edit ' + s.name}
                    onClick={() => setEditor({ source: s, existing: s })}
                  >
                    Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label={'Duplicate ' + s.name}
                    onClick={() => setEditor({ source: s })}
                  >
                    Duplicate
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={'Remove ' + s.name}
                    onClick={() => update(variants.filter((item) => item !== s))}
                  >
                    Remove
                  </Button>
                </div>
              </Card>
            ))}
          </div>
          <div>
            <Button
              disabled={!variants.length}
              onClick={() =>
                setResults(
                  [base, ...variants].map((scenario) => ({
                    scenario,
                    title,
                    run: study.simulate(scenario.settings),
                  })),
                )
              }
            >
              Run comparison
            </Button>
          </div>
          {results.length > 0 && <Comparison study={study} results={results} view={view} />}
        </>
      )}
    </div>
  )
}
