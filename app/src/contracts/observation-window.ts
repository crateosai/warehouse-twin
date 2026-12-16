/**
 * Imported operator motion is evidence of a work observation, not a shift-presence feed.
 * Keep an operator on screen through the inferred handling interval, then stop asserting
 * that they remain at their last scan location. Synthetic actors retain their authored
 * lifecycle and freight/trucks are unaffected.
 */
export const IMPORTED_OPERATOR_IDLE_GRACE_MS = 5_000

/**
 * The longest gap between one imported operator's tasks that still keeps them on screen.
 * Back-to-back work with a short pause is one person continuing, not leaving and returning.
 */
export const IMPORTED_OPERATOR_GAP_BRIDGE_MS = 120_000
