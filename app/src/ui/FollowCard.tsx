/**
 * The card that rides along with whoever you are following.
 *
 * Everything on it is read from the actor's own live state — `meta.activity` is written by
 * the flow reducers as they fold the event log, so the line describing what someone is
 * doing comes from the same events that move them across the floor. It cannot drift from
 * the animation, because it *is* the animation's state.
 *
 * Deliberately thin: role, what they are doing, what they are carrying, where. The
 * inspector already holds the full record, and a follow card that reproduced it would be a
 * second thing to read while trying to watch a person walk.
 */

import { useEffect, useState } from 'react'
import { Crosshair, X } from 'lucide-react'

import { Button } from '@/ui/primitives'

import { engine, useTwinStore } from '../store'
import { followAnchor } from './followAnchor'
import { lastWorked, stillFor } from './standing'

/** Live enough to read, far below the frame rate — the scene must stay off React's path. */
const REFRESH_MS = 200


/** Just what the card shows, flattened out of the actor so React can see it change. */
interface Task {
  visible: boolean
  role?: string
  equipment?: string
  activity?: string
  orderId?: string
  zone?: string
  carrying?: string
  /** How long they have been stationary, when that is long enough to be worth saying. */
  stillForMs?: number
}

export function FollowCard() {
  const selectedActorId = useTwinStore((s) => s.selectedActorId)
  const following = useTwinStore((s) => s.following)
  const setFollowing = useTwinStore((s) => s.setFollowing)
  const select = useTwinStore((s) => s.select)

  const [task, setTask] = useState<Task | undefined>()

  useEffect(() => {
    if (!selectedActorId) {
      setTask(undefined)
      return
    }
    let lastPush = 0
    let lastSignature = ''
    return engine.subscribe({
      onFrame: (world, at) => {
        const now = performance.now()
        if (now - lastPush < REFRESH_MS) return
        lastPush = now

        // A *copy*, not the actor. The playhead reuses one world object across frames and
        // mutates it in place — which is what keeps 240x off React's render path — so
        // handing the actor straight to `setState` gives React the same reference every
        // time and it correctly skips the update. The card then showed whatever the
        // person happened to be doing when you clicked them, for as long as you watched.
        const actor = world.actors[selectedActorId]
        const next: Task | undefined = actor && {
          visible: actor.visible,
          role: actor.meta?.role ? String(actor.meta.role) : undefined,
          equipment: actor.meta?.equipment ? String(actor.meta.equipment) : undefined,
          activity: actor.meta?.activity,
          orderId: actor.meta?.orderId,
          zone: actor.meta?.zone,
          carrying: actor.carrying ? (actor.meta?.lpn ?? 'load') : undefined,
          stillForMs: stillFor(lastWorked(actor.move?.endTs, actor.meta?.handledUntil), at),
        }

        // Re-render only when something on the card actually changed, rather than five
        // times a second regardless. The still-time is rounded to the minute it is
        // displayed at, so a ticking counter does not defeat this and re-render anyway.
        const signature = JSON.stringify(next ?? null)
        if (signature === lastSignature) return
        lastSignature = signature
        setTask(next)
      },
    })
  }, [selectedActorId])

  if (!selectedActorId || !task) return null

  return (
    <div
      // Positioned by the scene, which projects the actor's head into screen space each
      // frame. `left`/`top` stay at zero and the transform does the work, so there is no
      // layout pass per frame.
      ref={(el) => {
        followAnchor.el = el
      }}
      className="pointer-events-auto absolute left-0 top-0 w-64 rounded-lg border border-border bg-card p-2.5 shadow-lg"
    >
      {/* A stem down to the person, so the card reads as attached rather than floating
          near them. */}
      <span className="absolute left-1/2 top-full h-4 w-px -translate-x-1/2 bg-border" />
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="font-mono text-sm font-semibold">{selectedActorId}</span>
            {task.role && (
              <span className="text-[11px] uppercase tracking-wide opacity-60">
                {task.role.toLowerCase()}
              </span>
            )}
          </div>

          {/* The one line that matters, and the reason to follow someone at all. When
              they have stopped, that *is* the line — what they last did becomes context
              underneath it rather than a claim about the present. */}
          {task.stillForMs !== undefined ? (
            <>
              <p className="mt-1 text-sm leading-snug" style={{ color: 'var(--twin-worse)' }}>
                Waiting · {Math.round(task.stillForMs / 60_000)} min
              </p>
              {task.activity && (
                <p className="text-xs leading-snug opacity-60">last: {task.activity}</p>
              )}
            </>
          ) : (
            <p className="mt-1 text-sm leading-snug">
              {task.activity ?? (task.visible ? 'On the floor' : 'Off task')}
            </p>
          )}

          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] opacity-65">
            {task.equipment && <span>{task.equipment.toLowerCase().replace(/_/g, ' ')}</span>}
            {task.carrying && <span>carrying {task.carrying}</span>}
            {task.orderId && <span>{task.orderId}</span>}
            {task.zone && <span>{task.zone}</span>}
          </div>
        </div>

        <div className="flex shrink-0 gap-1">
          {/* Detach without losing the selection: you often want to keep someone pinned
              while looking somewhere else. */}
          <Button
            variant={following ? 'default' : 'outline'}
            size="sm"
            className="h-7 px-2"
            onClick={() => setFollowing(!following)}
            aria-pressed={following}
            title={following ? 'Stop following' : 'Follow again'}
          >
            <Crosshair className="h-3.5 w-3.5" />
          </Button>
          <Button variant="ghost" size="sm" className="h-7 px-2" onClick={() => select(null)}>
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
    </div>
  )
}
