import type { LevelBatch } from '../api/answers.ts'

const SPAN_MS = 60_000
const QUIETEST = -110
const LOUDEST = 0

/** A line of the last minute's levels, the newest at the right */
export const levelsPath = (
  batches: readonly LevelBatch[],
  width: number,
  height: number,
): string => {
  const points: string[] = []
  let agoMs = 0
  for (const { period_ms: periodMs, dbfs } of batches.toReversed()) {
    for (const level of dbfs.toReversed()) {
      if (agoMs > SPAN_MS) {
        break
      }
      const across = width * (1 - agoMs / SPAN_MS)
      points.push(
        `${across.toFixed(1)} ${levelHeight(level, height).toFixed(1)}`,
      )
      agoMs += periodMs
    }
  }
  return points.length === 0 ? `` : `M${points.join(`L`)}`
}

/** How far down a level is drawn */
export const levelHeight = (dbfs: number, height: number): number => {
  const within = Math.min(LOUDEST, Math.max(QUIETEST, dbfs))
  return (height * (LOUDEST - within)) / (LOUDEST - QUIETEST)
}
