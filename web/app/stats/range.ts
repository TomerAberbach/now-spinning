import { addDays, isoDay } from '../format/format.ts'

export const PRESETS = [
  { id: `30`, text: `30 days` },
  { id: `365`, text: `Year` },
  { id: `all`, text: `All` },
] as const

/** The API's query for a page's, whose range is a preset or two dates */
export const rangeQuery = (params: URLSearchParams, now: Date): string => {
  const query = new URLSearchParams()
  const days = params.get(`days`) ?? `365`
  const first = params.get(`first`)
  const last = params.get(`last`)
  if (first !== null && last !== null) {
    query.set(`first`, first)
    query.set(`last`, last)
  } else if (days !== `all`) {
    query.set(`first`, isoDay(addDays(now, 1 - Number(days))))
  }
  return query.toString()
}
