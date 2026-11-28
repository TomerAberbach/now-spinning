/** Which of four shades a value is drawn in, 0 for none and 4 for the most */
export const shadeOf = (value: number, most: number): number =>
  value <= 0 || most <= 0 ? 0 : Math.max(1, Math.ceil((4 * value) / most))

const point = (radius: number, turn: number): string => {
  const angle = (turn - 0.25) * 2 * Math.PI
  return `${(radius * Math.cos(angle)).toFixed(2)} ${(radius * Math.sin(angle)).toFixed(2)}`
}

/** An hour's part of a ring around the origin. The morning's ring is inside the
 * evening's */
export const hourPath = (hour: number): string => {
  const [inner, outer] = hour < 12 ? [45, 88] : [92, 140]
  const start = (hour % 12) / 12
  const end = start + 1 / 12
  return `M${point(inner, start)}L${point(outer, start)}A${outer} ${outer} 0 0 1 ${point(outer, end)}L${point(inner, end)}A${inner} ${inner} 0 0 0 ${point(inner, start)}Z`
}

export type Band = { name: string; path: string }

/** Bands stacked around a middle line, one point a column. A lone column fills
 * the width */
export const streamBands = (
  columned: readonly { name: string; values: readonly number[] }[],
  width: number,
  height: number,
): Band[] => {
  const series = columned.map(({ name, values }) => ({
    name,
    values: values.length === 1 ? [...values, ...values] : values,
  }))
  const columns = series[0]?.values.length ?? 0
  const totals = Array.from({ length: columns }, (_, column) =>
    series.reduce((sum, { values }) => sum + (values[column] ?? 0), 0),
  )
  const scale = height / Math.max(...totals, 1)
  const x = (column: number) => (column * width) / (columns - 1)
  const tops = totals.map(total => (height - total * scale) / 2)
  return series.map(({ name, values }) => {
    const top = [...tops]
    for (const [column, value] of values.entries()) {
      tops[column] = (tops[column] ?? 0) + value * scale
    }
    const edge = (heights: readonly number[], indexes: number[]) =>
      indexes
        .map(
          column =>
            `${x(column).toFixed(1)} ${(heights[column] ?? 0).toFixed(1)}`,
        )
        .join(`L`)
    const indexes = Array.from(values, (_, column) => column)
    return {
      name,
      path: `M${edge(top, indexes)}L${edge(tops, indexes.toReversed())}Z`,
    }
  })
}

/** The pairs of places next to each other among those a name is at */
export const arcsOf = (indexes: readonly number[]): [number, number][] =>
  indexes.slice(1).map((end, at) => [indexes[at] ?? end, end])

export const arcPath = (
  [start, end]: readonly [number, number],
  step: number,
  baseline: number,
): string => {
  const radius = ((end - start) * step) / 2
  return `M${start * step + step / 2} ${baseline}A${radius} ${radius} 0 0 1 ${end * step + step / 2} ${baseline}`
}

/** A line rising with its levels over a share of the width */
export const tracePath = (
  line: { levels: readonly number[]; start: number; end: number },
  width: number,
  baseline: number,
  height: number,
): string => {
  const from = line.start * width
  const span = (line.end - line.start) * width
  const last = Math.max(1, line.levels.length - 1)
  const drawn = line.levels
    .map(
      (level, at) =>
        `L${(from + (span * at) / last).toFixed(1)} ${(baseline - level * height).toFixed(1)}`,
    )
    .join(``)
  return `M0 ${baseline}L${from.toFixed(1)} ${baseline}${drawn}L${(from + span).toFixed(1)} ${baseline}L${width} ${baseline}`
}
