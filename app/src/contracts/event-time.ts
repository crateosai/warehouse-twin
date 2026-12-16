const calendarDate = /^([+-]\d{6}|\d{4})-(\d{2})-(\d{2})T/

export function parseEventTime(value: string): number | undefined {
  const date = calendarDate.exec(value)
  if (!date) return undefined
  const year = Number(date[1])
  const month = Number(date[2])
  const day = Number(date[3])
  const calendar = new Date(0)
  calendar.setUTCFullYear(year, month - 1, day)
  if (calendar.getUTCFullYear() !== year || calendar.getUTCMonth() + 1 !== month ||
      calendar.getUTCDate() !== day) return undefined
  const time = Date.parse(value)
  return Number.isSafeInteger(time) ? time : undefined
}
