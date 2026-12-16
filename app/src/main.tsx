import { lazy, StrictMode, Suspense, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { liveMonitoringEnabled } from './config/features'
import type { Replay } from './library/bundles'
import './index.css'

const App = lazy(() => import('./App'))
const SavedReplay = lazy(() => import('./ui/SavedReplay'))
const DemoLanding = lazy(() => import('./ui/DemoLanding'))
const LiveMonitor = liveMonitoringEnabled ? lazy(() => import('./live/LiveMonitor')) : null
const params = new URLSearchParams(window.location.search)
const liveSite = params.get('live')
const openReplay =
  !params.has('live') && ['dataset', 'view', 'autoplay', 'speed', 'renderMetrics'].some((key) => params.has(key))

function TwinEntry() {
  const [customSource, setCustomSource] = useState<Replay>()
  if (LiveMonitor && liveSite !== null) return <LiveMonitor site={liveSite} />
  if (!params.has('live') && (params.has('replay') || params.get('dataset') === 'osprey'))
    return <SavedReplay params={params} />
  if (openReplay || customSource)
    return <App customSource={customSource?.source} replayMode={customSource?.mode} />
  return <DemoLanding onCreate={setCustomSource} />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Suspense
      fallback={
        <main className="p-6" role="status">
          Loading Warehouse Twin…
        </main>
      }
    >
      <TwinEntry />
    </Suspense>
  </StrictMode>,
)
