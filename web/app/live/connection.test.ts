import { expect, test } from 'vitest'
import type { LiveState } from '../api/answers.ts'
import { connectionAfter, lastHeard } from './connection.ts'
import type { Connection } from './connection.ts'

const LIVE: LiveState = {
  audio: {
    turntable: `idle`,
    level_dbfs: null,
    floor_dbfs: null,
    levels: [],
    dropped_blocks: 0,
    identify: null,
    not_in_collection: null,
  },
  playing: { kind: `nothing` },
  panel: null,
  renewals: {},
}
const CONNECTED: Connection = {
  state: `live`,
  last: { live: LIVE, at: 1, since: 1 },
}

test(`a lost stream keeps what was last heard`, () => {
  const lost = connectionAfter(CONNECTED, { type: `lost` })

  expect(lost.state).toBe(`reconnecting`)
  expect(lastHeard(lost)).toStrictEqual({ live: LIVE, at: 1, since: 1 })
})

test(`a stream lost for too long is offline until it is heard again`, () => {
  const lost = connectionAfter(CONNECTED, { type: `lost` })
  const overdue = connectionAfter(lost, { type: `overdue` })
  const retried = connectionAfter(overdue, { type: `lost` })
  const heard = connectionAfter(retried, { type: `heard`, live: LIVE, at: 2 })

  expect([overdue.state, retried.state, heard.state]).toStrictEqual([
    `offline`,
    `offline`,
    `live`,
  ])
})

test(`an overdue timer that fires once the stream is back changes nothing`, () => {
  expect(connectionAfter(CONNECTED, { type: `overdue` })).toBe(CONNECTED)
})

test(`a null state means the listening process is stopped`, () => {
  const stopped = connectionAfter(CONNECTED, {
    type: `heard`,
    live: null,
    at: 2,
  })

  expect(stopped).toStrictEqual({
    state: `stopped`,
    last: { live: LIVE, at: 1, since: 1 },
  })
})

test(`a first connection that takes too long is offline`, () => {
  const overdue = connectionAfter({ state: `connecting` }, { type: `overdue` })

  expect(overdue).toStrictEqual({ state: `offline`, last: null })
})

test.each([
  { gap: `a short`, at: 30_001, since: 1 },
  { gap: `a long`, at: 60_001, since: 60_001 },
])(`after $gap gap, it is heard since $since`, ({ at, since }) => {
  const heard = connectionAfter(CONNECTED, { type: `heard`, live: LIVE, at })

  expect(lastHeard(heard)?.since).toBe(since)
})
