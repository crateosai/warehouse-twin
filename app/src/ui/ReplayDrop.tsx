import { useEffect, useRef, useState } from 'react'
import { Download, Upload, X } from 'lucide-react'
import smallLight from './media/small-light.webp'
import smallDark from './media/small-dark.webp'
import { SampleOptions } from './WarehouseLibrary'
import { fromInput, osprey, type Replay } from '../library/bundles'
import { save } from '../library/storage'
import { localReplayInputs } from '../datasource/local-replay'
import { Button } from './primitives'

function ImagePreview({ file }: { file: File }) {
  const [url, setUrl] = useState<string>()
  const [unavailable, setUnavailable] = useState(false)
  useEffect(() => {
    if (!/\.(?:png|jpe?g|webp|avif)$/i.test(file.name) && !/^image\/(?:png|jpeg|webp|avif)$/i.test(file.type))
      return
    const url = URL.createObjectURL(file)
    setUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  if (!url || unavailable) return null
  return (
    <img
      src={url}
      alt={`Preview of ${file.name}`}
      onError={() => setUnavailable(true)}
      className="h-10 w-14 shrink-0 rounded border border-border bg-background object-contain"
    />
  )
}

export function ReplayDrop({ onCreate, importing, theme }: { theme: 'dark' | 'light'; importing: boolean; onCreate: (source: Replay) => void }) {
  const [sample, setSample] = useState(false)
  const [persist, setPersist] = useState(true)
  const [name, setName] = useState('')
  const nextId = useRef(0)
  const [entries, setEntries] = useState<{ id: number; file: File }[]>([])
  const [dragging, setDragging] = useState(false)
  const [pending, setPending] = useState<'open' | 'download' | 'sample'>()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const files = entries.map((entry) => entry.file)
  const replay = localReplayInputs(files)

  async function loadSample() {
    setPending('sample')
    setError('')
    try {
      const { files } = await osprey()
      setEntries(
        Object.entries(files).map(([filename, blob]) => ({
          id: nextId.current++,
          file: new File([blob], filename, { type: 'application/json' }),
        })),
      )
      setSample(true)
      setPersist(false)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setPending(undefined)
    }
  }

  function add(input: FileList) {
    if (!input.length || pending) return
    const additions = Array.from(input, (file) => ({ id: nextId.current++, file }))
    setEntries((current) => [...current, ...additions])
    setMessage('')
    setError('')
  }

  async function open() {
    if (!replay) return
    setPending('open')
    setError('')
    try {
      const result = await fromInput(replay)
      if (persist) {
        try {
          const id = await save(result, name)
          const address = new URL(window.location.href)
          address.searchParams.set('replay', id)
          address.hash = ''
          window.history.replaceState(null, '', address)
        } catch {
          throw Error(
            'Could not save in this browser. Free some storage or uncheck Save in My warehouses to open once.',
          )
        }
      }
      onCreate(result)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setPending(undefined)
    }
  }

  async function download() {
    setPending('download')
    setMessage('')
    setError('')
    try {
      const { buildAgentHandoff } = await import('../datasource/agent-handoff')
      const bytes = await buildAgentHandoff(files)
      const url = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: 'application/zip' }))
      const link = document.createElement('a')
      link.href = url
      link.download = 'warehouse-agent-handoff.zip'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setMessage('Give the ZIP to your coding agent in a Twin checkout. Start with AGENT-HANDOFF.md.')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setPending(undefined)
    }
  }

  return (
    <div className="mt-4">
      {!sample && (
        <label
          id="warehouse-drop"
          tabIndex={-1}
          className={`group flex cursor-pointer items-center gap-3 rounded-xl border border-dashed p-4 transition-colors focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 ${dragging ? 'border-foreground bg-muted' : 'border-border hover:bg-muted'} ${pending ? 'cursor-wait opacity-70' : ''}`}
          onDragOver={(event) => {
            event.preventDefault()
            event.dataTransfer.dropEffect = pending ? 'none' : 'copy'
            if (!pending) setDragging(true)
          }}
          onDragLeave={(event) => {
            if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)))
              setDragging(false)
          }}
          onDrop={(event) => {
            event.preventDefault()
            setDragging(false)
            add(event.dataTransfer.files)
          }}
        >
          <Upload className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="min-w-0">
            <span className="block text-sm font-semibold">Drop your warehouse files</span>
            <span className="text-sm text-muted-foreground">or choose files</span>
          </span>
          <input
            type="file"
            multiple
            aria-label="Choose warehouse files"
            className="sr-only"
            disabled={Boolean(pending)}
            onChange={(event) => {
              if (event.currentTarget.files) add(event.currentTarget.files)
              event.currentTarget.value = ''
            }}
          />
        </label>
      )}
      {importing && !entries.length && (
        <section className="mt-4 flex items-center gap-4 rounded-xl bg-muted/60 p-4">
          <img src={theme === 'dark' ? smallDark : smallLight} alt="" className="hidden w-32 rounded-lg sm:block" />
          <div className="space-y-2">
            <h3 className="font-semibold">No files yet?</h3>
            <p>
              Try a small warehouse with four synthetic picks. See which files you need and check the first stock
              change in 3D.
            </p>
            <Button size="sm" variant="outline" onClick={loadSample} disabled={!!pending}>
              Try sample files
            </Button>
          </div>
        </section>
      )}
      {sample && (
        <section className="space-y-2">
          <h3 className="font-semibold">Small picking warehouse · 4 synthetic picks</h3>
          <p>
            The facility file supplies the layout and opening stock. The event file contains four picks. The
            handling file is empty because there are no worker or robot tracks.
          </p>
          <p>
            Choose <strong>Open replay</strong>, then press Play. At 13:01:00 UTC, bin B-07 goes from 18 BLUE units
            to 16.
          </p>
        </section>
      )}
      {entries.length > 0 && (
        <>
          <ul
            aria-label="Selected files"
            className="mt-3 max-h-44 divide-y divide-border overflow-auto rounded-lg border border-border"
          >
            {entries.map(({ id, file }) => (
              <li key={id} className="flex items-center justify-between gap-3 px-3 py-1 text-sm">
                <span className="flex min-w-0 items-center gap-2">
                  <ImagePreview file={file} />
                  <span title={file.name} className="truncate">
                    {file.name}
                  </span>
                </span>
                {!sample && (
                  <Button
                    aria-label={`Remove ${file.name}`}
                    size="icon"
                    variant="ghost"
                    disabled={Boolean(pending)}
                    onClick={() => {
                      setEntries((current) => current.filter((entry) => entry.id !== id))
                      setMessage('')
                      setError('')
                    }}
                  >
                    <X aria-hidden="true" className="h-4 w-4" />
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {replay && (
            <div className="mt-3 grid gap-2 text-sm">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={persist} onChange={(e) => setPersist(e.target.checked)} />
                Save in My warehouses on this browser
              </label>
              {persist && (
                <input
                  className="fui-input rounded-md border border-border bg-card px-3 py-2"
                  aria-label="Replay name"
                  maxLength={64}
                  placeholder="Replay name (optional)"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              )}
            </div>
          )}
          {!replay && importing && (
            <p role="alert" className="mt-3">
              Choose a replay ZIP or a complete set of replay files. For a drawing or raw export, use Create
              warehouse.
            </p>
          )}
          {!importing && (
            <p className="mt-3 text-sm text-muted-foreground">
              The ZIP includes all selected files. Remove confidential data before sharing. Your coding agent may
              send files to its provider. Ask it to follow AGENT-HANDOFF.md. Bring back facility.json,
              events.epcis.json and handling.json to open the 3D replay.
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            {replay && (
              <Button onClick={open} disabled={Boolean(pending)}>
                {pending === 'open' ? 'Checking files…' : 'Open replay'}
              </Button>
            )}
            {sample && (
              <Button
                variant="outline"
                onClick={() => {
                  setSample(false)
                  setEntries([])
                  setPersist(true)
                  setName('')
                  setError('')
                }}
              >
                Use my files
              </Button>
            )}
            {!importing && (
              <Button
                onClick={download}
                variant={replay ? 'outline' : 'default'}
                disabled={Boolean(pending)}
                className="gap-2"
              >
                <Download aria-hidden="true" className="h-4 w-4" />
                {pending === 'download' ? 'Preparing ZIP…' : 'Download agent handoff'}
              </Button>
            )}
          </div>
        </>
      )}
      {sample && <SampleOptions />}
      {error && (
        <p className="mt-2 break-words text-sm text-destructive" role="alert">
          {error}
        </p>
      )}
      {message && (
        <p className="mt-2 text-sm text-muted-foreground" role="status">
          {message}
        </p>
      )}
    </div>
  )
}
