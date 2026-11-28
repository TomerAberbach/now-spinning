import { expect, test } from 'vitest'
import { linesPath, viewAround, zoomed } from './map.ts'

const NEW_YORK = { latitude: 40, longitude: -74 }
const LONDON = { latitude: 52, longitude: 0 }

test(`a view holds every place with room around it`, () => {
  const view = viewAround([NEW_YORK, LONDON])

  expect(view.west).toBeLessThan(-74)
  expect(view.west + view.width).toBeGreaterThan(0)
  expect(view.north).toBeGreaterThan(52)
  expect(view.north - view.height).toBeLessThan(40)
})

test(`a view of one place shows the land around it`, () => {
  expect(viewAround([LONDON]).height).toBe(8)
})

test(`zooming keeps the middle`, () => {
  const view = viewAround([LONDON])
  const closer = zoomed(view, 0.5)

  expect(closer.height).toBe(view.height / 2)
  expect(closer.north - closer.height / 2).toBeCloseTo(52)
})

test(`only lines that reach into the view are drawn, north upward`, () => {
  const inView = [0, 520, 10, 530]
  const farAway = [1500, -300, 1510, -310]

  expect(linesPath([inView, farAway], viewAround([LONDON]))).toBe(
    `M0 -52L1 -53`,
  )
})
