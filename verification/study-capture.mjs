import { writeFile } from 'node:fs/promises'
import { join } from 'node:path'

export async function captureStudyFrame(readFrame, output, name) {
  const attempts = 3
  for (let attempt = 1; attempt <= attempts; attempt++) {
    let png
    try {
      png = await readFrame()
    } catch (error) {
      if (error.name !== 'TimeoutError' || attempt === attempts) {
        throw new Error(`Missing study evidence ${name} after attempt ${attempt}`, { cause: error })
      }
      console.warn(`Retrying ${name} after screenshot timeout ${attempt}/${attempts}`)
      continue
    }
    if (png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
        png.subarray(-8, -4).toString('ascii') !== 'IEND') {
      throw new Error(`Incomplete study evidence ${name}`)
    }
    await writeFile(join(output, name), png)
    return
  }
}
