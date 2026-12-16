import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'
import {
  compareLivePicks, createLivePickReader, readLiveFrame, readLiveHistory, readLiveSnapshot,
} from '../app/src/contracts/live'
import { readEvents, readFacility, writeEvents, type FacilityDocument } from '../app/src/contracts/warehouse'
import fixture from '../schemas/fixtures/live-v1.json'
import { DATASET_DIR } from './fixture'

describe('live delivery v1', () => {
  it('reads the published snapshot, history, and stream fixtures', () => {
    expect(readLiveSnapshot(fixture.snapshot)).toEqual(fixture.snapshot)
    expect(readLiveHistory(fixture.history)).toEqual(fixture.history)
    for (const frame of [fixture.pickFrame, fixture.statusFrame, fixture.resetFrame]) {
      expect(readLiveFrame(frame)).toEqual(frame)
    }
  })

  it('rejects epoch changes, sequence gaps, and unavailable history', () => {
    const otherEpoch = { ...fixture.pickFrame.previous, epoch: 'another-epoch' }
    expect(() => readLiveFrame({ ...fixture.pickFrame, previous: otherEpoch })).toThrow('event sequence')
    const next = { ...fixture.pickFrame.cursor, sequence: 2 }
    expect(() => readLiveFrame({ ...fixture.pickFrame, cursor: next })).toThrow('event sequence')
    expect(() => readLiveHistory({ ...fixture.history, floor: fixture.history.cursor })).toThrow('retained range')
    expect(() => readLiveSnapshot({ ...fixture.snapshot, floor: next })).toThrow('rewind range')
    expect(() => readLiveSnapshot({ ...fixture.snapshot, picks: [...fixture.snapshot.picks, ...fixture.snapshot.picks] }))
      .toThrow('Duplicate pick faces')
  })

  it('uses replay event ordering even when receipt order is different', () => {
    const [pick] = fixture.snapshot.picks
    const later = { ...pick, eventTime: pick.eventTime + 1, receivedAt: pick.receivedAt - 1 }
    expect(compareLivePicks(later, pick)).toBeGreaterThan(0)
    const ascii = { ...pick, id: 'Z' }
    const accented = { ...pick, id: 'é' }
    const astral = { ...pick, id: '\u{10000}' }
    const bmp = { ...pick, id: '\uE000' }
    expect([accented, ascii, bmp, astral].sort(compareLivePicks)).toEqual([ascii, accented, astral, bmp])
  })
})

describe('live EPCIS intake', () => {
  let facility: FacilityDocument

  beforeAll(async () => {
    facility = readFacility(JSON.parse(await readFile(join(DATASET_DIR, 'facility.json'), 'utf8')))
  })

  function sourcePick(ts: number, qty = 5) {
    return writeEvents([{
      id: 'pick-live-001', ts, type: 'PICK_CONFIRM', system: 'WMS', fromLoc: 'A11E01-L0',
      refs: { sku: 'SKU-0193' }, payload: { qty },
    }], facility, ts, 'b'.repeat(64))
  }

  it('shares pick decoding with replay while preserving the EPCIS event URI', () => {
    const document = sourcePick(facility.meta.windowStart + 1)
    const [record] = document.epcisBody.eventList
    const [replayed] = readEvents(document, facility)
    const observed = createLivePickReader(facility)(record)
    expect(observed).toEqual({
      id: replayed.id,
      eventId: record.eventID,
      location: replayed.fromLoc,
      sku: replayed.refs.sku,
      quantity: replayed.payload?.qty,
      eventTime: replayed.ts,
    })
  })

  it('accepts observations after the static shift window and preserves replay rejection', () => {
    const document = sourcePick(facility.meta.windowEnd + 1)
    const [record] = document.epcisBody.eventList
    expect(createLivePickReader(facility)(record).eventTime).toBe(facility.meta.windowEnd + 1)
    expect(() => readEvents(document, facility)).toThrow('outside the facility replay window')
  })

  it('detects an EPCIS declaration even when the prior event ID is reused', () => {
    const time = facility.meta.windowStart + 1
    const [record] = sourcePick(time).epcisBody.eventList
    const [zeroQuantity] = sourcePick(time, 0).epcisBody.eventList
    const read = createLivePickReader(facility)
    expect(() => read({ ...record, errorDeclaration: { declarationTime: new Date(time + 1).toISOString() } }))
      .toThrow('errorDeclaration requires reconciliation')
    expect(() => read(zeroQuantity)).toThrow('positive EPCIS pick observation')
    expect(() => read({ ...record, 'twin:site': 'some-other-site' })).toThrow('invalid event time, time zone offset, or site')
  })
})
