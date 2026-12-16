import {
  assertLayoutMatches,
  DatasetValidationError,
  validateDatasetContract,
} from '../contracts/validate-dataset'
import { readEvents, readFacility } from '../contracts/warehouse'
import { describeCsvFacility, importCsv } from './csv'

export async function csvDocuments(csv: File, layout: File) {
  const original = readFacility(JSON.parse(await layout.text()))
  const events = await importCsv(await csv.text(), original)
  const input = new TextEncoder().encode(JSON.stringify({ events, facility: original }))
  const hash = await crypto.subtle.digest('SHA-256', input)
  const datasetId = Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('')
  const facility = describeCsvFacility(original, events, datasetId)
  assertLayoutMatches(facility.meta)
  const problems = validateDatasetContract({
    meta: facility.meta,
    master: facility.master,
    events: readEvents(events, facility),
    handling: [],
  })
  if (problems.length) throw new DatasetValidationError(problems)

  return { facility, events }
}
