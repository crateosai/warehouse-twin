import type { DatasetSource } from '../contracts/replay.ts'
import { readEvents, readFacility, readHandling } from '../contracts/warehouse.ts'
import type { BundleEncoding } from './gzip.ts'

export type ReadBundleJson = (name: string, encoding: BundleEncoding) => Promise<unknown>

export class WarehouseBundleSource implements DatasetSource {
  private facilityPromise?: ReturnType<typeof this.readFacility>
  private readonly read: ReadBundleJson

  constructor(read: ReadBundleJson) {
    this.read = read
  }

  private readFacility() {
    return this.read('facility.json', 'identity').then(readFacility)
  }

  facility() { return this.facilityPromise ??= this.readFacility() }
  async meta() { return (await this.facility()).meta }
  async master() { return (await this.facility()).master }

  async events() {
    const facility = await this.facility()
    return readEvents(await this.read('events.epcis.json', facility.meta.encoding), facility)
  }

  async handling() {
    const { meta } = await this.facility()
    return readHandling(await this.read('handling.json', meta.encoding))
  }
}
