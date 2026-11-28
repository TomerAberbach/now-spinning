import type { LevelBatch } from '../api/answers.ts'

export type Level = {
  at: number
  dbfs: number
  /** How far apart its batch's levels are */
  periodMs: number
}

export type Levels = {
  /** The number of the last batch taken in */
  batch: number | null
  /** Over the last minute, oldest first */
  levels: readonly Level[]
}

export const NO_LEVELS: Levels = { batch: null, levels: [] }

/** How far back levels are kept */
const SPAN_MS = 60_000

/** With a batch just heard, unless it was taken in before: the state is
 * repeated while no new levels are measured */
export const levelsAfter = (
  { batch: lastBatch, levels }: Levels,
  { batch, at }: { batch: LevelBatch; at: number },
): Levels => {
  if (batch.number === lastBatch) {
    return { batch: lastBatch, levels }
  }
  const added = batch.dbfs.map((dbfs, index) => ({
    at: at - (batch.dbfs.length - 1 - index) * batch.period_ms,
    dbfs,
    periodMs: batch.period_ms,
  }))
  const firstAt = added[0]?.at ?? at
  return {
    batch: batch.number,
    levels: [...levels.filter(level => level.at < firstAt), ...added].filter(
      level => at - level.at <= SPAN_MS,
    ),
  }
}

const QUIETEST = -110
const LOUDEST = 0
/** How much longer than their period levels are apart where a batch was late or
 * missed. A longer stretch is one nothing was heard in */
const LATE_MS = 2500

/** A line of the levels over the last minute, the newest at the right, broken
 * where none were heard */
export const levelsPath = (
  levels: readonly Level[],
  now: number,
  width: number,
  height: number,
): string =>
  levels
    .map(({ at, dbfs, periodMs }, index) => {
      const previous = levels[index - 1]
      const isStart =
        previous === undefined || at - previous.at > periodMs + LATE_MS
      const across = width * (1 - (now - at) / SPAN_MS)
      return `${isStart ? `M` : `L`}${across.toFixed(1)} ${levelHeight(dbfs, height).toFixed(1)}`
    })
    .join(``)

/** How far down a level is drawn */
export const levelHeight = (dbfs: number, height: number): number => {
  const within = Math.min(LOUDEST, Math.max(QUIETEST, dbfs))
  return (height * (LOUDEST - within)) / (LOUDEST - QUIETEST)
}
