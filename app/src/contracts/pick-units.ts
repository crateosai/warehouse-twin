/** A pick already counts the lowest pickable units. A supplied UOM needs conversion upstream. */
export function hasPickUnit(value: unknown): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  return Object.entries(value).some(([key, unit]) =>
    key.trim().toLowerCase() === 'uom' && unit !== undefined,
  )
}

export function hasPickPayloadUnit(payload?: { attributes?: unknown; [key: string]: unknown }): boolean {
  return hasPickUnit(payload) || hasPickUnit(payload?.attributes)
}
