/**
 * The DOM node the follow card lives in, shared with the scene so it can be positioned.
 *
 * The card has to sit above a moving person, which means moving every frame — and pushing
 * screen coordinates through React at frame rate is exactly what the rest of this app is
 * built to avoid. So the card renders once and the scene writes its transform directly,
 * the same arrangement the zone labels already use.
 *
 * A mutable holder rather than a DOM query: the scene reads it in a hot loop, and the
 * component owns the element's lifetime.
 */
export const followAnchor: { el: HTMLElement | null } = { el: null }
