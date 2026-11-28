import { expect, test } from 'vitest'
import { rangeQuery } from './range.ts'

const NOW = new Date(2026, 10, 27, 12)

test.each([
  [`days=30`, `first=2026-10-29`],
  [`days=all`, ``],
  [``, `first=2025-11-28`],
  [`first=2026-01-01&last=2026-01-31`, `first=2026-01-01&last=2026-01-31`],
])(`a page at ?%s asks for ?%s`, (page, asked) => {
  expect(rangeQuery(new URLSearchParams(page), NOW)).toBe(asked)
})
