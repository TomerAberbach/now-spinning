import type { Place } from '../api/answers.ts'

export type MapView = {
  west: number
  north: number
  width: number
  height: number
}

const ASPECT = 4 / 3

/** The part of the world that holds the places with room around them, in
 * degrees, as a map drawn with a degree as wide as it is high */
export const viewAround = (places: readonly Place[]): MapView => {
  const longitudes = places.map(({ longitude }) => longitude)
  const latitudes = places.map(({ latitude }) => latitude)
  const west = Math.min(...longitudes)
  const east = Math.max(...longitudes)
  const south = Math.min(...latitudes)
  const north = Math.max(...latitudes)
  const height = Math.max(
    (north - south) * 1.4,
    ((east - west) * 1.4) / ASPECT,
    8,
  )
  return centered((west + east) / 2, (north + south) / 2, height)
}

export const zoomed = (view: MapView, factor: number): MapView =>
  centered(
    view.west + view.width / 2,
    view.north - view.height / 2,
    Math.min(180, Math.max(0.5, view.height * factor)),
  )

/** Moved by a share of itself */
export const panned = (
  view: MapView,
  right: number,
  down: number,
): MapView => ({
  ...view,
  west: view.west + right * view.width,
  north: view.north - down * view.height,
})

const centered = (
  longitude: number,
  latitude: number,
  height: number,
): MapView => ({
  west: longitude - (height * ASPECT) / 2,
  north: latitude + height / 2,
  width: height * ASPECT,
  height,
})

/** The file keeps a coordinate in tenths of a degree */
const STEPS_PER_DEGREE = 10

export type Land = { land: number[][]; borders: number[][] }

/** One path of every line that reaches into the view, north upward */
export const linesPath = (lines: readonly number[][], view: MapView): string =>
  lines
    .filter(line => reaches(line, view))
    .map(line => {
      let path = ``
      for (let at = 0; at < line.length; at += 2) {
        path += `${at === 0 ? `M` : `L`}${(line[at] ?? 0) / STEPS_PER_DEGREE} ${-(line[at + 1] ?? 0) / STEPS_PER_DEGREE}`
      }
      return path
    })
    .join(``)

const reaches = (line: readonly number[], view: MapView): boolean => {
  let west = Infinity
  let east = -Infinity
  let south = Infinity
  let north = -Infinity
  for (let at = 0; at < line.length; at += 2) {
    const longitude = (line[at] ?? 0) / STEPS_PER_DEGREE
    const latitude = (line[at + 1] ?? 0) / STEPS_PER_DEGREE
    west = Math.min(west, longitude)
    east = Math.max(east, longitude)
    south = Math.min(south, latitude)
    north = Math.max(north, latitude)
  }
  return (
    east >= view.west &&
    west <= view.west + view.width &&
    north >= view.north - view.height &&
    south <= view.north
  )
}
