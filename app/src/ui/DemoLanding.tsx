import { ArrowUpRight, Import, Plus, Warehouse } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { Replay } from '../library/bundles'
import { WarehouseLibrary } from './WarehouseLibrary'
import robotDark from './media/robot-picking-dark.webp'
import robotLight from './media/robot-picking-light.webp'
import shiftDark from './media/shift-dark.webp'
import shiftLight from './media/shift-light.webp'
import cartDark from './media/cart-dark.webp'
import cartLight from './media/cart-light.webp'
import robotsDark from './media/robots-dark.webp'
import robotsLight from './media/robots-light.webp'
import shuttleDark from './media/shuttle-dark.webp'
import shuttleLight from './media/shuttle-light.webp'
import { ReplayDrop } from './ReplayDrop'
import { Help } from './help/Help'
import { ThemeToggle } from './ThemeToggle'
import { useTheme } from './theme'
import { studyDemosEnabled } from '../config/features'
import { Button } from './primitives'
import { WarehouseDialog } from './WarehouseDialog'

function demoLink(dataset: string, view?: string) {
  const current = new URLSearchParams(window.location.search)
  const target = new URLSearchParams({ dataset })
  if (view) target.set('view', view)
  for (const key of ['fidelity', 'theme']) {
    const value = current.get(key)
    if (value) target.set(key, value)
  }
  return '?' + target
}

const examples = [
  {
    title: 'Robot picking',
    image: { light: robotLight, dark: robotDark },
    description: 'Follow 27 mobile robots as they deliver inventory to pick stations.',
    href: () => demoLink('amr'),
    guide: 'robot-demo',
  },
  {
    title: 'Warehouse shift',
    image: { light: shiftLight, dark: shiftDark },
    description: 'Trace a full shift from receiving through packing and shipping.',
    href: () => demoLink('shift'),
  },
  ...(studyDemosEnabled
    ? [
        {
          title: 'Cart picking',
          image: { light: cartLight, dark: cartDark },
          description: 'Watch workers collect orders with carts in the picking aisles.',
          href: () => demoLink('cart', 'pick-aisles'),
        },
        {
          title: 'Shuttle storage',
          image: { light: shuttleLight, dark: shuttleDark },
          description: 'See automated shuttles bring totes to workers for the same orders.',
          href: () => demoLink('shuttle', 'ASRS-01'),
        },
        {
          title: 'Robot-assisted picking',
          image: { light: robotsLight, dark: robotsDark },
          description: 'Follow robots as they carry cartons between workers in the pick aisles for the same orders.',
          href: () => demoLink('robots', 'robots'),
        },
      ]
    : []),
]

type Workflow = 'create' | 'import'
function initialWorkflow(): Workflow | undefined {
  if (location.hash === '#create-replay') return 'create'
  if (location.hash === '#import-twin') return 'import'
}

export default function DemoLanding({ onCreate }: { onCreate: (source: Replay) => void }) {
  const { theme, isDark, toggle } = useTheme()
  const [workflow, setWorkflow] = useState(initialWorkflow)
  useEffect(() => {
    const update = () => setWorkflow(initialWorkflow())
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  function close() {
    if (initialWorkflow()) history.replaceState(history.state, '', location.pathname + location.search)
    setWorkflow(undefined)
  }
  return (
    <div className="min-h-full bg-background px-5 text-foreground sm:px-8">
      <header className="mx-auto flex max-w-6xl items-center gap-2 border-b border-border py-4 text-sm font-semibold">
        <Warehouse className="h-5 w-5" aria-hidden="true" /> <span>Warehouse Twin</span>
        <div className="ml-auto flex gap-2">
          <Help screen="menu" />
          <ThemeToggle isDark={isDark} toggle={toggle} />
        </div>
      </header>
      <main className="mx-auto grid max-w-6xl gap-10 pb-12 pt-9 sm:pt-12">
        <div className="flex flex-wrap items-center justify-between gap-5">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">Warehouse replay and simulation</h1>
            <p className="mt-2 text-sm text-muted-foreground sm:text-base">
              Build a warehouse, replay a shift and compare what-if scenarios.
            </p>
          </div>
          <div className="grid w-full gap-2 sm:flex sm:w-auto">
            <Button
              data-guide="warehouse-drop"
              aria-haspopup="dialog"
              className="gap-2"
              onClick={() => setWorkflow('create')}
            >
              <Plus size={16} />
              Create warehouse
            </Button>
            <Button
              data-guide="warehouses"
              aria-haspopup="dialog"
              variant="outline"
              className="gap-2"
              onClick={() => setWorkflow('import')}
            >
              <Import size={16} />
              Import replay
            </Button>
          </div>
        </div>
        <WarehouseLibrary theme={theme} />
        <section aria-labelledby="examples-title">
          <h2 id="examples-title" className="mb-1 text-xl font-semibold tracking-tight">
            Explore examples
          </h2>
          <p className="mb-4 text-sm text-muted-foreground">
            These examples use synthetic warehouse layouts and activity data.
          </p>
          <div className="grid gap-5 sm:grid-cols-2">
            {examples.map(({ title, image, description, href, guide }) => {
              const content = (
                <>
                  <img className="aspect-[2/1] w-full object-cover" src={image[theme]} alt="" />
                  <span className="block p-4">
                    <span className="flex items-center justify-between gap-2 font-semibold">
                      {title}
                      <ArrowUpRight size={17} aria-hidden />
                    </span>
                    <span className="mt-1.5 block text-sm leading-relaxed text-muted-foreground">
                      {description}
                    </span>
                  </span>
                </>
              )
              const style =
                'flex min-w-0 flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition-colors hover:border-foreground/60 focus-visible:outline focus-visible:outline-offset-4'
              return (
                <a key={title} href={href()} aria-label={title} data-guide={guide} className={style}>
                  {content}
                </a>
              )
            })}
          </div>
        </section>
      </main>
      {(workflow === 'create' || workflow === 'import') && (
        <WarehouseDialog close={close} title={workflow === 'create' ? 'Create warehouse' : 'Import replay'}>
          {workflow === 'create' ? (
            <>
              <p>
                Start with a floor plan or an activity export. Download the handoff for your coding agent, then
                import the replay it builds.
              </p>
              <ul aria-label="Files to upload" className="space-y-2 leading-relaxed text-muted-foreground">
                <li>
                  <strong className="font-medium text-foreground">Floor plan</strong> (PDF, PNG, JPG) with a scale
                  or one known distance.
                </li>
                <li>
                  <strong className="font-medium text-foreground">Activity export</strong> (CSV, XLSX, EPCIS JSON)
                  with timestamps, bin IDs, SKUs and quantities.
                </li>
                <li>
                  <strong className="font-medium text-foreground">Inventory</strong> (CSV, XLSX, JSON) with opening
                  stock for each bin and SKU to calculate replay balances. Lot, status or container detail can come
                  with it.
                </li>
                <li>
                  <strong className="font-medium text-foreground">Optional records and context</strong> such as an
                  item master, orders, ASNs, photos, shift schedules or notes.
                </li>
              </ul>
            </>
          ) : (
            <p>
              Choose a Twin replay ZIP, or select facility.json, events.epcis.json and handling.json together. You
              can also open a mapped CSV with its matching facility JSON and opening balances. Twin keeps columns
              and attributes it does not read.
            </p>
          )}
          <ReplayDrop theme={theme} onCreate={onCreate} importing={workflow === 'import'} />
          <p className="text-xs text-muted-foreground">
            Twin reads files locally. Saved replays stay in this browser until deleted or site data is cleared.
          </p>
        </WarehouseDialog>
      )}
    </div>
  )
}
