import { lazy, memo, Suspense, useCallback, useMemo, useState } from 'react'
import { Moon, Sun, Warehouse } from 'lucide-react'
import { layoutSourceLabel } from '../config/layoutSource'
import { compareLivePicks, sameLiveStream, type LivePick } from '../contracts/live'
import { Badge, Button } from '../ui/primitives'
import { useTheme } from '../ui/theme'
import { feedStatus } from './session'
import { useLiveMonitor } from './useLiveMonitor'

const FIELD = 'h-10 w-full rounded-md border border-border bg-card px-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2'
const WarehouseScene = lazy(() => import('./WarehouseScene'))

function Time({ value, timeZone }: { value: number; timeZone: string }) {
  const formatter = useMemo(() => new Intl.DateTimeFormat(undefined, {
    timeZone, dateStyle: 'medium', timeStyle: 'long',
  }), [timeZone])
  return <time dateTime={new Date(value).toISOString()}>{formatter.format(value)}</time>
}

const relativeTime = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

function observationAge(eventTime: number, at: number): string {
  const seconds = Math.max(0, Math.floor((at - eventTime) / 1000))
  if (seconds < 60) return relativeTime.format(-seconds, 'second')
  if (seconds < 3600) return relativeTime.format(-Math.floor(seconds / 60), 'minute')
  if (seconds < 86_400) return relativeTime.format(-Math.floor(seconds / 3600), 'hour')
  return relativeTime.format(-Math.floor(seconds / 86_400), 'day')
}

function Evidence({ pick, timeZone, selectedFace, packaging, at }: {
  pick?: LivePick; timeZone: string; selectedFace: string; packaging?: string; at: number
}) {
  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="live-evidence-heading">
      <h2 className="font-semibold" id="live-evidence-heading">Pick evidence</h2>
      {selectedFace && <p className="mt-1 font-mono text-xs text-muted-foreground">{selectedFace}</p>}
      <output
        className="mt-3 block break-words text-lg font-semibold" aria-label="Last confirmed pick" aria-live="off"
        data-event-id={pick?.eventId} data-received-at={pick?.receivedAt}
      >
        {pick ? `${pick.sku} · ${pick.quantity}${packaging ? ` ${packaging.toLowerCase()}` : ''}` : (selectedFace ? 'No confirmed pick' : 'Select a pick face')}
      </output>
      {pick && (
        <dl className="mt-4 grid gap-3 text-sm">
          <div>
            <dt className="text-xs text-muted-foreground">Source event time</dt>
            <dd><Time value={pick.eventTime} timeZone={timeZone} /> <span className="whitespace-nowrap text-xs text-muted-foreground">({observationAge(pick.eventTime, at)})</span></dd>
          </div>
          <div><dt className="text-xs text-muted-foreground">Gateway receipt</dt><dd><Time value={pick.receivedAt} timeZone={timeZone} /></dd></div>
          <div><dt className="text-xs text-muted-foreground">EPCIS event ID</dt><dd className="break-all font-mono text-xs">{pick.eventId}</dd></div>
        </dl>
      )}
    </section>
  )
}

const PickFilters = memo(function PickFilters({ zones, faces, selectedZone, selectedFace, selectZone, selectFace }: {
  zones: readonly string[]
  faces: readonly string[]
  selectedZone: string
  selectedFace: string
  selectZone: (value: string) => void
  selectFace: (value: string) => void
}) {
  return (
    <section className="grid gap-3 rounded-lg border border-border bg-card p-4" aria-label="Pick filters">
      <label className="grid gap-1 text-sm">Zone
        <select className={FIELD} value={selectedZone} onChange={event => selectZone(event.target.value)}>
          <option value="">All zones</option>
          {zones.map(option => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-sm">Pick face
        <select className={FIELD} value={selectedFace} onChange={event => selectFace(event.target.value)}>
          <option value="">Select a location</option>
          {faces.map(option => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>
    </section>
  )
})

export default function LiveMonitor({ site }: { site: string }) {
  const { isDark, toggle } = useTheme()
  const [enteredToken, setEnteredToken] = useState('')
  const [zone, setZone] = useState('')
  const [face, setFace] = useState('')
  const selectZone = useCallback((selection: string) => { setZone(selection); setFace('') }, [])
  const {
    authorized, view, now, historical, active, returning, historyPage, seekMessage,
    loginMessage, seeking, connect, disconnect, pause, seek, returnToLive,
  } = useLiveMonitor(site)
  const displayed = authorized && view.connection !== 'authorization-required' ? historical ?? active : null
  const displayedFacility = displayed?.facility.facility
  const locations = displayedFacility?.master.locations
  const timeZone = displayedFacility?.timeZone ?? 'UTC'
  const status = feedStatus(view, performance.now())
  const zones = useMemo(() => [...new Set(Object.values(locations ?? {}).map(location => location.zone))].sort(), [locations])
  const selectedZone = zones.includes(zone) ? zone : ''
  const faces = useMemo(() => Object.values(locations ?? {}).filter(location => !selectedZone || location.zone === selectedZone)
    .map(location => location.id).sort(), [locations, selectedZone])
  const selectedLocation = locations?.[face]
  const selectedFace = selectedLocation && (!selectedZone || selectedLocation.zone === selectedZone) ? face : ''
  const recent = useMemo(() => {
    const byZone = new Map<string, LivePick>()
    for (const pick of displayed?.cut.picks.values() ?? []) {
      const pickZone = locations?.[pick.location]?.zone
      if (!pickZone) continue
      const previous = byZone.get(pickZone)
      if (!previous || compareLivePicks(pick, previous) > 0) byZone.set(pickZone, pick)
    }
    return byZone
  }, [displayed?.cut.picks, locations])

  const validSite = site.length > 0 && site.length <= 120 && site !== '.' && site !== '..'
  const cut = displayed?.cut
  const selected = cut?.picks.get(selectedFace)
  const liveFrame = useMemo(() => cut && ({
    picks: cut.picks, at: historical ? cut.receivedAt : now, selectedFace, zone: selectedZone,
    historical: Boolean(historical),
  }), [cut, historical, now, selectedFace, selectedZone])
  const comparable = Boolean(active && cut && sameLiveStream(active.cut.cursor, cut.cursor))
  const floor = Math.max(cut?.floor.sequence ?? 0, historyPage?.floor.sequence ?? 0)

  return (
    <main
      className="min-h-screen bg-background px-4 py-4 text-foreground sm:px-7 sm:py-6" data-live-monitor
      data-live-sequence={view.cut?.cursor.sequence} data-live-view-sequence={cut?.cursor.sequence}
      data-live-event-id={view.lastApplied?.eventId}
      data-live-received-at={view.lastApplied?.receivedAt} data-live-applied-count={view.appliedCount}
      data-live-coalesced-count={view.coalescedCount}
    >
      <div className="mx-auto max-w-screen-2xl">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
          <div className="flex items-center gap-3">
            <Warehouse className="h-6 w-6" aria-hidden="true" />
            <div>
              <h1 className="text-xl font-semibold">Live pick observations</h1>
              {validSite && <p className="text-xs text-muted-foreground">{displayedFacility?.master.facility.name ?? site}</p>}
            </div>
          </div>
          <nav aria-label="Warehouse views" className="flex items-center gap-3">
            <a href="?dataset=shift" className="text-sm underline">Shift replay</a>
            {authorized && <Button variant="outline" size="sm" onClick={() => disconnect()}>Disconnect</Button>}
            <Button variant="outline" size="icon" onClick={toggle} aria-label="Toggle theme">
              {isDark ? <Sun className="h-4 w-4" aria-hidden="true" /> : <Moon className="h-4 w-4" aria-hidden="true" />}
            </Button>
          </nav>
        </header>

        {!validSite && (
          <section className="mt-6 max-w-lg rounded-lg border border-border bg-card p-5">
            <h2 className="font-semibold">Open a warehouse</h2>
            {site && <p className="mt-2 text-sm" role="alert">Enter a valid site ID.</p>}
            <form className="mt-3 flex flex-col gap-3" method="get">
              <label className="flex flex-col gap-1 text-sm">Site ID<input name="live" className={FIELD} required maxLength={120} /></label>
              <Button type="submit" className="self-start">Open warehouse</Button>
            </form>
          </section>
        )}

        {validSite && !authorized && (
          <section className="mt-6 max-w-lg rounded-lg border border-border bg-card p-5">
            <h2 className="font-semibold">Connect to the feed</h2>
            {loginMessage && <p className="mt-2 text-sm" role="alert">{loginMessage}</p>}
            <form className="mt-3 flex flex-col gap-3" onSubmit={event => {
              event.preventDefault()
              connect(enteredToken)
              setEnteredToken('')
            }}>
              <label className="flex flex-col gap-1 text-sm">Reader token<input className={FIELD} type="password" autoComplete="off" required maxLength={2048} value={enteredToken} onChange={event => setEnteredToken(event.target.value)} /></label>
              <Button type="submit" className="self-start">Connect</Button>
            </form>
          </section>
        )}

        {authorized && (
          <div className="my-4 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg border border-border bg-card px-4 py-3 text-sm">
            <Badge aria-label="Feed status" role="status" variant={status === 'Stale' || status === 'Disconnected' ? 'destructive' : 'secondary'}>{status}</Badge>
            <p><span className="text-muted-foreground">Source check-in</span>{' '}{view.source?.checkedAt == null ? 'Unknown' : <Time value={view.source.checkedAt} timeZone={timeZone} />}</p>
            {view.source?.reason && <p className="break-all text-sm text-muted-foreground">{view.source.reason}</p>}
            {!displayed && status === 'Disconnected' && <p className="text-muted-foreground">Waiting to reconnect to the live gateway.</p>}
          </div>
        )}

        {displayed && displayedFacility && cut && liveFrame && (
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(16rem,22rem)]">
            <section className="min-w-0" aria-labelledby="live-map-heading">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h2 id="live-map-heading" className="font-semibold">Pick activity</h2>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">{layoutSourceLabel(displayedFacility.meta) ?? (displayedFacility.meta.seed !== undefined ? 'Synthetic layout' : 'Facility layout')}</Badge>
                  <span className="flex items-center gap-1.5 text-xs text-muted-foreground"><span className="h-2 w-2 rounded-full bg-[var(--twin-highlight)]" />Confirmed pick location</span>
                </div>
              </div>
              <Suspense fallback={<p className="p-4 text-sm" role="status">Loading the 3D warehouse…</p>}>
                <WarehouseScene facility={displayedFacility} frame={liveFrame} onSelect={setFace} />
              </Suspense>
              <section className="mt-4 rounded-lg border border-border bg-card p-4" aria-label="Receipt history">
                <div className="flex flex-wrap items-center gap-2">
                  {historical ? (
                    <>
                      <Badge>Historical view</Badge>
                      <span className="text-sm">Receipt <Time value={cut.receivedAt} timeZone={timeZone} /></span>
                      <Button variant="outline" size="sm" disabled={seeking || returning || !comparable || cut.cursor.sequence <= floor} onClick={() => void seek(cut.cursor.sequence - 1)}>Rewind one receipt</Button>
                      <Button variant="outline" size="sm" disabled={seeking || returning || !comparable || cut.cursor.sequence >= (active?.cut.cursor.sequence ?? 0)} onClick={() => void seek(cut.cursor.sequence + 1)}>Forward one receipt</Button>
                      <Button size="sm" disabled={returning} onClick={returnToLive}>Return to live</Button>
                    </>
                  ) : <Button variant="outline" size="sm" onClick={pause}>Pause live view</Button>}
                </div>
                {historical && comparable && Boolean(historyPage?.events.length) && (
                  <label className="mt-3 flex max-w-xs flex-col gap-1 text-sm">
                    Recent receipts
                    <select className={FIELD} disabled={seeking || returning} value="" onChange={event => { if (event.target.value) void seek(Number(event.target.value)) }}>
                      <option value="">Select a receipt</option>
                      {[...(historyPage?.events ?? [])].reverse().map(({ cursor, pick }) => (
                        <option key={cursor.sequence} value={cursor.sequence}>{cursor.sequence} · {pick.location}</option>
                      ))}
                    </select>
                  </label>
                )}
                {returning && <p role="status" className="mt-2 text-sm">Catching up before returning to live.</p>}
                {seekMessage && <p role="status" className="mt-2 text-sm">{seekMessage}</p>}
              </section>
            </section>

            <aside className="flex min-w-0 flex-col gap-4" aria-label="Pick inspector">
              <PickFilters zones={zones} faces={faces} selectedZone={selectedZone} selectedFace={selectedFace} selectZone={selectZone} selectFace={setFace} />
              <Evidence pick={selected} timeZone={timeZone} selectedFace={selectedFace} packaging={selected && displayedFacility.master.skus[selected.sku]?.pickUnit} at={historical ? cut.receivedAt : now} />
              <section className="rounded-lg border border-border bg-card p-4" aria-labelledby="live-zones-heading">
                <h2 className="font-semibold" id="live-zones-heading">Latest pick by zone</h2>
                {(selectedZone ? recent.has(selectedZone) : recent.size > 0) ? (
                  <ul className="mt-2 grid gap-2 text-sm">
                    {(selectedZone ? [selectedZone] : zones).map(option => {
                      const pick = recent.get(option)
                      return pick ? (
                        <li key={option} className="border-t border-border pt-2">
                          <button className="block break-all text-left underline focus-visible:outline" onClick={() => { setZone(option); setFace(pick.location) }}>{option} · {pick.location}</button>
                          <p className="text-xs text-muted-foreground"><Time value={pick.eventTime} timeZone={timeZone} /></p>
                        </li>
                      ) : null
                    })}
                  </ul>
                ) : <p className="mt-2 text-sm text-muted-foreground">No confirmed picks yet.</p>}
              </section>
            </aside>
          </div>
        )}
      </div>
    </main>
  )
}
