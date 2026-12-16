import { useMemo, useState } from 'react'
import type { Dataset } from '../contracts/replay'
import { destinations, type Installation } from '../runtime/studies/sdk'
import { studies } from './study-library'
import { Button } from './primitives'

export function LineEditor({
  dataset,
  source,
  tail,
  onChange,
}: {
  dataset: Dataset
  source: Installation
  tail: Installation[]
  onChange: (tail: Installation[]) => void
}) {
  const [pending, setPending] = useState('')
  const [location, setLocation] = useState('')
  const line = [source, ...tail]
  const output = line[line.length - 1].machine.ports.output
  const used = new Set(line.map((station) => station.placement))
  const options = useMemo(
    () =>
      studies.flatMap(({ machine }) =>
        machine && machine.ports.input === output ? [{ machine, locations: destinations(machine, dataset) }] : [],
      ),
    [dataset, output],
  )
  const available = options
    .map(({ machine, locations }) => ({ machine, locations: locations.filter((id) => !used.has(id)) }))
    .filter((item) => item.locations.length)
  const choice = available.find((item) => item.machine.id === pending) ?? available[0]
  const destination = choice?.locations.includes(location) ? location : choice?.locations[0]
  return (
    <section aria-label="Simulation line" className="mb-4 grid gap-2 rounded-lg border border-border p-3">
      <div className="flex items-center justify-between gap-2">
        <strong>Simulation line</strong>
        {!!tail.length && (
          <Button variant="ghost" size="sm" onClick={() => onChange(tail.slice(0, -1))}>
            Remove last station
          </Button>
        )}
      </div>
      <ol className="text-xs">
        {line.map(({ machine, placement }, i) => (
          <li key={placement}>
            {i + 1}. {machine.title} · {placement} · {machine.ports.input} →{' '}
            {machine.ports.operation && machine.ports.operation + ' → '}
            {machine.ports.output}
          </li>
        ))}
      </ol>
      {choice && destination ? (
        <div className="study-editor flex flex-wrap items-end gap-2">
          <label>
            Downstream equipment
            <select
              className="fui-select"
              value={choice.machine.id}
              onChange={(e) => {
                setPending(e.target.value)
                setLocation('')
              }}
            >
              {available.map(({ machine }) => (
                <option key={machine.id} value={machine.id}>
                  {machine.title}
                </option>
              ))}
            </select>
          </label>
          <label>
            Destination
            <select className="fui-select" value={destination} onChange={(e) => setLocation(e.target.value)}>
              {choice.locations.map((id) => (
                <option key={id}>{id}</option>
              ))}
            </select>
          </label>
          <Button
            variant="outline"
            onClick={() => onChange([...tail, { machine: choice.machine, placement: destination }])}
          >
            Connect station
          </Button>
        </div>
      ) : (
        <p>No further compatible placements for {output}.</p>
      )}
      <p className="text-xs text-muted-foreground">
        Only the first station receives baseline inputs. Each next station receives simulated completions.
      </p>
    </section>
  )
}
