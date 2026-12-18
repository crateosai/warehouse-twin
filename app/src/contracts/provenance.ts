export type Provenance = 'observed' | 'derived' | 'modeled' | 'synthetic'

/**
 * Strongest first. A value takes the weakest provenance of its inputs, which is the largest
 * index here: one modeled input makes a derived value modeled, one synthetic input makes
 * anything synthetic.
 */
export const PROVENANCE_ORDER: readonly Provenance[] = ['observed', 'derived', 'modeled', 'synthetic']

export function weakestProvenance(a: Provenance, b: Provenance): Provenance {
  return PROVENANCE_ORDER.indexOf(a) >= PROVENANCE_ORDER.indexOf(b) ? a : b
}

export function isProvenance(value: unknown): value is Provenance {
  return typeof value === 'string' && (PROVENANCE_ORDER as readonly string[]).includes(value)
}

/** Aspect name -> the provenance of everything in the bundle under that aspect. */
export type Grounding = Record<string, Provenance>

/** What a site-day bundle must say something about. */
export const SITE_ASPECTS = ['layout', 'motion', 'timestamps', 'inventory', 'orders', 'resources'] as const

/**
 * Why a grounding block is unacceptable, or nothing.
 *
 * Every named aspect must be present with one of the four words, and a synthetic bundle may
 * say nothing but `synthetic`: a generated day that claims an observed timestamp is the one
 * lie this vocabulary exists to make impossible. Extra aspects are allowed and checked the
 * same way, so an adapter can say more than the minimum without saying it wrongly.
 */
export function groundingProblems(
  grounding: unknown,
  aspects: readonly string[],
  kind: 'synthetic' | 'imported',
): string[] {
  if (typeof grounding !== 'object' || grounding === null || Array.isArray(grounding)) {
    return ['meta.grounding must be an object of aspect -> provenance']
  }
  const problems: string[] = []
  const block = grounding as Record<string, unknown>
  for (const aspect of aspects) if (!(aspect in block)) problems.push(`meta.grounding.${aspect} is missing`)
  for (const [aspect, value] of Object.entries(block)) {
    if (!isProvenance(value)) {
      problems.push(`meta.grounding.${aspect} is ${JSON.stringify(value)}; expected one of ${PROVENANCE_ORDER.join(', ')}`)
    } else if (kind === 'synthetic' && value !== 'synthetic') {
      problems.push(`meta.grounding.${aspect} is ${value} on a synthetic bundle; a generated bundle is synthetic in every aspect`)
    }
  }
  return problems
}
