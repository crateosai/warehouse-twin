import { catalog, type StudyModule } from '../runtime/studies/definition'
const definitions = import.meta.glob<StudyModule>('../runtime/studies/*.study.ts', {
  eager: true,
  import: 'default',
})
export const studies = catalog(
  Object.values(definitions).sort(
    (a, b) => Number(!!a.machine) - Number(!!b.machine) || a.title.localeCompare(b.title),
  ),
)
