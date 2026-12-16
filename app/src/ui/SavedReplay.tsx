import { useEffect, useState } from 'react'
import { load } from '../library/storage'
import { model, prepare, osprey, type Replay } from '../library/bundles'
import { defaults } from '../runtime/replay-variants'
import App from '../App'

export default function SavedReplay({ params }: { params: URLSearchParams }) {
  const [replay, setReplay] = useState<Replay>()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    async function read() {
      const id = params.get('replay')
      if (id) return prepare(await load(id))
      const mode = params.get('mode') ?? 'recorded'
      if (mode !== 'synthetic' && mode !== 'recorded' && mode !== 'reconstructed')
        throw Error('Unknown replay mode')
      return model(await osprey(), mode, defaults)
    }
    read().then(
      (result) => {
        if (active) setReplay(result)
      },
      (e) => {
        if (active) setError(e.message)
      },
    )
    return () => {
      active = false
    }
  }, [params])
  if (replay) return <App customSource={replay.source} replayMode={replay.mode} />
  return (
    <main className="grid min-h-screen place-content-center gap-4 p-6">
      <p role={error ? 'alert' : 'status'}>{error || 'Opening replay…'}</p>
      <a className="underline" href="./">
        Main menu
      </a>
    </main>
  )
}
