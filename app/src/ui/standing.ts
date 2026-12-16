/**
 * Is this person working, or standing still?
 *
 * Pure, and deliberately not inside the card. The card had no answer at all: it showed
 * `meta.activity` — the last thing the reducers saw someone do — and kept showing it, so a
 * picker motionless for fifteen minutes waiting on a replenishment read exactly like one
 * mid-pick. Someone following that picker reasonably concluded the replay was broken.
 *
 * Separate from the component because it is the part that can be wrong by a factor of
 * sixty, and a threshold nobody can test is a threshold nobody should trust.
 */

/**
 * How long someone must have been stationary before it is worth saying so.
 *
 * Two minutes, comfortably past any single handling step — a pick is 20-45 s and a pack
 * under two — so normal work is never labelled as waiting.
 */
export const STILL_AFTER_MS = 120_000

/**
 * Milliseconds stationary, floored to the minute the card displays, or `undefined` while
 * they are working.
 *
 * Floored rather than exact so the value only changes once a minute. The card re-renders
 * on a change of signature, and a live millisecond count would change every frame — which
 * would put a 240x replay back on React's render path, the exact cost the whole follow
 * implementation exists to avoid.
 *
 * `lastMoveEnd` is the end of the actor's last move. An actor keeps its last move forever,
 * so "has no move" means never moved, not idle — conflating the two made an equivalent
 * check vacuous elsewhere in this codebase.
 */
/**
 * When someone last moved or handled anything, whichever is later, or `undefined` if they
 * have done neither. A person who works where they stand, a station associate or a sort
 * lane's palletizer, handles freight without a move of their own, so their last
 * walk alone read a palletizer building a pallet as waiting. Reducers record the end of
 * such handling as `meta.handledUntil`.
 */
export function lastWorked(lastMoveEnd: number | undefined, handledUntil: unknown): number | undefined {
  const handled = typeof handledUntil === 'number' ? handledUntil : undefined
  if (lastMoveEnd === undefined) return handled
  return handled === undefined ? lastMoveEnd : Math.max(lastMoveEnd, handled)
}

export function stillFor(lastMoveEnd: number | undefined, at: number): number | undefined {
  if (lastMoveEnd === undefined) return undefined
  const still = at - lastMoveEnd
  return still >= STILL_AFTER_MS ? Math.floor(still / 60_000) * 60_000 : undefined
}
