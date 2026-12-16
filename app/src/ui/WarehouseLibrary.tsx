import { useEffect, useState } from 'react'
import { ArrowUpRight, Warehouse } from 'lucide-react'
import { download, model, osprey, prepare } from '../library/bundles'
import { list, load, remove, rename, save, type Entry } from '../library/storage'
import { defaults, modes, type Mode } from '../runtime/replay-variants'
import { WarehouseDialog } from './WarehouseDialog'
import { Button } from './primitives'

export function WarehouseLibrary({ theme }: { theme: 'dark' | 'light' }) {
  const [entries, setEntries] = useState<Entry[]>([])
  const [error, setError] = useState('')
  const refresh = async () => setEntries((await list()).sort((a, b) => b.saved - a.saved))
  useEffect(() => {
    refresh().catch(() => setError('Browser storage unavailable. You can still open files without saving.'))
  }, [])

  const [site, setSite] = useState<string>()
  const [all, setAll] = useState(false)
  const groups = new Map<string, Entry[]>()
  for (const entry of entries) {
    const group = groups.get(entry.site) ?? []
    group.push(entry)
    groups.set(entry.site, group)
  }
  const selected = site ? groups.get(site) : undefined
  if (error) return <p role="alert">{error}</p>
  if (!entries.length) return null
  return (
    <section aria-label="My warehouses">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-xl font-semibold tracking-tight">My warehouses</h2>
        {groups.size > 3 && (
          <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>
            {all ? 'Show fewer' : 'View all (' + groups.size + ')'}
          </Button>
        )}
      </div>
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {[...groups.values()].slice(0, all ? undefined : 3).map((group) => {
          const first = group[0]
          const thumbnail = group.find((entry) => entry.previews?.[theme])?.previews?.[theme]
            ?? group.find((entry) => entry.thumbnail)?.thumbnail
          const scenarios = group.filter((entry) => entry.mode !== 'recorded').length
          return (
            <button
              key={first.site}
              onClick={() => setSite(first.site)}
              aria-haspopup="dialog"
              className="min-w-0 overflow-hidden rounded-xl border border-border bg-card text-left hover:border-foreground/60 focus-visible:outline focus-visible:outline-offset-4"
            >
              {thumbnail ? (
                <img
                  className="aspect-[2/1] w-full bg-muted object-cover"
                  src={thumbnail}
                  alt={'3D preview of ' + first.warehouse}
                />
              ) : (
                <span className="grid aspect-[2/1] place-items-center bg-muted text-muted-foreground">
                  <Warehouse size={36} />
                </span>
              )}
              <span className="block p-4">
                <span className="flex items-center justify-between gap-2 font-semibold">
                  <span className="truncate">{first.warehouse}</span>
                  <ArrowUpRight size={17} />
                </span>
                <span className="mt-1 block text-sm text-muted-foreground">
                  {group.length} {group.length === 1 ? 'replay' : 'replays'}
                  {scenarios > 0 && ' · ' + scenarios + ' modeled'}
                </span>
              </span>
            </button>
          )
        })}
      </div>
      {selected && <Project group={selected} close={() => setSite(undefined)} refresh={refresh} />}
    </section>
  )
}

function Project({ group, close, refresh }: { group: Entry[]; close: () => void; refresh: () => Promise<void> }) {
  const [error, setError] = useState('')
  const [editing, setEditing] = useState('')
  const [change, setChange] = useState('')
  const [pending, setPending] = useState(false)
  const [base, setBase] = useState('')
  async function act(task: () => Promise<unknown>) {
    setPending(true)
    setError('')
    try {
      await task()
      await refresh()
      setEditing('')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setPending(false)
    }
  }

  return (
    <WarehouseDialog title={group[0].warehouse} close={close}>
      {base ? (
        <RunEditor
          base={base}
          sourceName={group.find((entry) => entry.id === base)?.name}
          cancel={() => setBase('')}
        />
      ) : (
        <>
          <p className="text-muted-foreground">
            {group[0].locations} locations in the latest layout · Saved in this browser
          </p>
          <h3 className="font-semibold">Replays and scenarios</h3>
          {group.map((entry) => (
            <div className="flex flex-wrap items-center gap-2 border-t border-border py-2 text-sm" key={entry.id}>
              <div className="min-w-0 flex-1 basis-52">
                <div className="break-words font-medium">{entry.name}</div>
                <div className="text-xs text-muted-foreground">
                  {entry.origin ?? 'Source unspecified'} · {modes[entry.mode]} ·{' '}
                  {new Date(entry.start).toISOString().slice(0, 10)} · {entry.events} events · Layout{' '}
                  {entry.revision.split(':').pop()}
                </div>
              </div>
              {editing === entry.id ? (
                <>
                  <input
                    aria-label="New replay name"
                    className="fui-input rounded-md border border-border bg-card p-2"
                    maxLength={64}
                    value={change}
                    onChange={(e) => setChange(e.target.value)}
                  />
                  <Button
                    size="sm"
                    disabled={!change.trim() || pending}
                    onClick={() => act(() => rename(entry.id, change))}
                  >
                    Save name
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setEditing('')}>
                    Cancel
                  </Button>
                </>
              ) : (
                <>
                  <a
                    href={'?replay=' + entry.id}
                    className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 font-semibold text-primary-foreground"
                  >
                    Open <ArrowUpRight size={14} />
                  </a>
                  {entry.mode === 'recorded' && (
                    <Button size="sm" variant="outline" onClick={() => setBase(entry.id)}>
                      New scenario
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setEditing(entry.id)
                      setChange(entry.name)
                    }}
                  >
                    Rename
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={pending}
                    onClick={() => act(async () => download(await load(entry.id)))}
                  >
                    Export ZIP
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={pending}
                    onClick={() => {
                      if (window.confirm('Delete “' + entry.name + '” from this browser?')) {
                        act(() => remove(entry.id))
                      }
                    }}
                  >
                    Delete
                  </Button>
                </>
              )}
            </div>
          ))}

          {error && <p role="alert">{error}</p>}
        </>
      )}
    </WarehouseDialog>
  )
}

export function SampleOptions() {
  const [base, setBase] = useState('')
  return (
    <details className="mt-3 space-y-3">
      <summary className="cursor-pointer text-sm font-medium">Compare with modeled movement</summary>
      {base ? (
        <RunEditor base={base} cancel={() => setBase('')} />
      ) : (
        <>
          <p>These alternatives open separately. Only Event replay uses the four picks without adding movement.</p>
          <Button size="sm" variant="outline" onClick={() => setBase('osprey')}>
            Configure a run
          </Button>
          <div className="grid gap-3 sm:grid-cols-3">
            {(Object.keys(modes) as Mode[]).map((m) => (
              <a
                key={m}
                href={'?dataset=osprey&mode=' + m + '&speed=6&autoplay=1'}
                className="rounded-xl border border-border bg-background p-4 hover:bg-muted"
              >
                <div className="flex items-center justify-between text-sm font-semibold">
                  {modes[m]} <ArrowUpRight size={16} />
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {
                    {
                      recorded: '4 sample picks · No tracks',
                      reconstructed: 'Same 4 picks · 1 modeled worker',
                      synthetic: '12 generated picks · 1 worker + 1 AMR',
                    }[m]
                  }
                </div>
              </a>
            ))}
          </div>
        </>
      )}
    </details>
  )
}

function RunEditor({ base, sourceName, cancel }: { base: string; sourceName?: string; cancel: () => void }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [mode, setMode] = useState<Exclude<Mode, 'recorded'>>('reconstructed')
  const [settings, setSettings] = useState(defaults)
  const [name, setName] = useState('')

  async function act(task: () => Promise<void>) {
    setPending(true)
    setError('')
    try {
      await task()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <form
        className="study-editor grid gap-3 rounded-xl border border-border bg-card p-5 text-sm"
        onSubmit={(event) => {
          event.preventDefault()
          void act(async () => {
            const original = base === 'osprey' ? await osprey() : await prepare(await load(base))
            const replay = await model(original, mode, settings)
            if (base === 'osprey') await save(original, 'Original picks')
            const id = await save(replay, name)
            window.location.assign('?replay=' + id + '&speed=6&autoplay=1')
          })
        }}
      >
        <h3 className="font-semibold">
          Create a run from {base === 'osprey' ? 'Small picking warehouse' : sourceName}
        </h3>
        <div className="flex flex-wrap gap-3">
          <label>
            Creation mode
            <select
              className="fui-select"
              value={mode}
              onChange={(e) => setMode(e.target.value === 'synthetic' ? 'synthetic' : 'reconstructed')}
            >
              <option value="reconstructed">{modes.reconstructed}</option>
              <option value="synthetic">{modes.synthetic}</option>
            </select>
          </label>
          <label>
            Replay name
            <input
              className="fui-input"
              maxLength={64}
              placeholder={modes[mode] + ' run'}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          {(['workers', 'robots', 'picks', 'interval'] as const)
            .filter((k) => mode === 'synthetic' || k === 'workers')
            .map((key) => (
              <label key={key}>
                {
                  {
                    workers: 'Workers',
                    robots: 'Robots',
                    picks: 'Unit picks',
                    interval: 'Seconds between picks',
                  }[key]
                }
                <input
                  className="fui-input"
                  required
                  type="number"
                  min={key === 'interval' ? 5 : key === 'robots' ? 0 : 1}
                  max={key === 'picks' ? 1000 : key === 'interval' ? 600 : 8}
                  value={Number.isNaN(settings[key]) ? '' : settings[key]}
                  onChange={(e) => setSettings({ ...settings, [key]: e.target.valueAsNumber })}
                />
              </label>
            ))}
        </div>
        <p className="text-xs text-muted-foreground">
          {mode === 'reconstructed'
            ? 'Retains original pick times and quantities. Requires a pick-only export without worker assignments.'
            : 'Generates demand, opening stock and independent robot trips.'}{' '}
          Requires a rectangular plan with mapped racks. Routes avoid racks and fixtures. No collision simulation.
        </p>
        <div className="flex gap-2">
          <Button type="submit" disabled={pending}>
            Save and open
          </Button>
          <Button variant="outline" onClick={cancel}>
            Cancel
          </Button>
        </div>
      </form>
      {error && <p role="alert">{error}</p>}
    </>
  )
}
