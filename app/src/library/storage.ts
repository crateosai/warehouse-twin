import { fingerprint, type Files, type Replay } from './bundles'
import { dataLabel, modes, type Mode } from '../runtime/replay-variants'
export interface Entry {
  origin?: string
  thumbnail?: string
  previews?: Partial<Record<'light' | 'dark', string>>
  id: string
  site: string
  warehouse: string
  revision: string
  name: string
  mode: Mode
  start: number
  saved: number
  locations: number
  events: number
}

async function transaction<T>(
  mode: IDBTransactionMode,
  operation: (meta: IDBObjectStore, files: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const open = indexedDB.open('warehouse-replays', 1)
    open.onupgradeneeded = () => {
      open.result.createObjectStore('meta', { keyPath: 'id' })
      open.result.createObjectStore('files')
    }
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => reject(open.error)
  })
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(['meta', 'files'], mode)
      tx.onabort = () => reject(tx.error ?? new Error('Local save failed'))
      const result = operation(tx.objectStore('meta'), tx.objectStore('files'))
      tx.oncomplete = () => resolve(result.result)
    })
  } finally {
    db.close()
  }
}
export const list = (): Promise<Entry[]> => transaction('readonly', (store) => store.getAll())
export async function load(id: string): Promise<Files> {
  const files = await transaction('readonly', (_, store) => store.get(id))
  if (!files) throw Error('Replay unavailable. Open it in the browser where you saved it or import its ZIP.')
  return files
}
export async function save(replay: Replay, name: string) {
  const {
    files,
    dataset: { master, meta, events },
    mode,
  } = replay
  const id = await fingerprint(files)
  const entry: Entry = {
    id,
    site: master.facility.id,
    warehouse: master.facility.name,
    revision: meta.layoutHash,
    mode,
    origin: dataLabel(meta),
    name: name.trim() || meta.source?.label || modes[mode],
    start: meta.windowStart,
    saved: Date.now(),
    locations: Object.keys(master.locations).length,
    events: events.length,
  }
  await transaction('readwrite', (store, data) => {
    const prior = store.get(id)
    prior.onsuccess = () => {
      if (!prior.result) {
        data.put(files, id)
        store.add(entry)
      }
    }
    return prior
  })
  return id
}
export const remove = (id: string) =>
  transaction('readwrite', (store, data) => {
    data.delete(id)
    return store.delete(id)
  })
export const rename = (id: string, name: string) =>
  transaction('readwrite', (store) => {
    const prior = store.get(id)
    prior.onsuccess = () => {
      if (prior.result && name.trim()) store.put({ ...prior.result, name: name.trim() })
    }
    return prior
  })

export function savePreview(id: string, canvas: HTMLCanvasElement, theme: 'light' | 'dark') {
  const preview = document.createElement('canvas')
  preview.width = 320
  preview.height = 180
  const ctx = preview.getContext('2d')
  if (!ctx || !canvas.width || !canvas.height) return
  const scale = Math.min(preview.width / canvas.width, preview.height / canvas.height)
  const w = canvas.width * scale,
    h = canvas.height * scale
  ctx.drawImage(canvas, (preview.width - w) / 2, (preview.height - h) / 2, w, h)
  preview.toBlob(
    (blob) => {
      if (!blob) return
      const reader = new FileReader()
      reader.onload = () => {
        const thumbnail = reader.result
        if (typeof thumbnail !== 'string') return
        void transaction('readwrite', (store) => {
          const prior = store.get(id)
          prior.onsuccess = () => {
            const entry = prior.result
            if (entry && !entry.previews?.[theme]) {
              store.put({ ...entry, previews: { ...entry.previews, [theme]: thumbnail } })
            }
          }
          return prior
        }).catch(() => {})
      }
      reader.readAsDataURL(blob)
    },
    'image/webp',
    0.8,
  )
}
