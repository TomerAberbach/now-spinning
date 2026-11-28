import type { LiveState } from '../api/answers.ts'

/** What the page knows of the process that listens */
export type Connection =
  | { state: `connecting` }
  | { state: `live`; live: LiveState; at: number }
  /** The web process answers, and the one that listens doesn't */
  | { state: `stopped`; last: Heard | null }
  | { state: `reconnecting`; last: Heard | null }
  | { state: `offline`; last: Heard | null }

type Heard = { live: LiveState; at: number }

type ConnectionEvent =
  | { type: `heard`; live: LiveState | null; at: number }
  | { type: `lost` }
  | { type: `overdue` }

export const connectionAfter = (
  connection: Connection,
  event: ConnectionEvent,
): Connection => {
  switch (event.type) {
    case `heard`:
      return event.live === null
        ? { state: `stopped`, last: lastHeard(connection) }
        : { state: `live`, live: event.live, at: event.at }
    case `lost`:
      return connection.state === `offline`
        ? connection
        : { state: `reconnecting`, last: lastHeard(connection) }
    case `overdue`:
      return connection.state === `reconnecting` ||
        connection.state === `connecting`
        ? { state: `offline`, last: lastHeard(connection) }
        : connection
  }
}

export const lastHeard = (connection: Connection): Heard | null => {
  switch (connection.state) {
    case `connecting`:
      return null
    case `live`:
      return { live: connection.live, at: connection.at }
    case `stopped`:
    case `reconnecting`:
    case `offline`:
      return connection.last
  }
}

/** Whether a record is on, between its tracks included */
export const isPlaying = (live: LiveState | undefined): boolean =>
  live !== undefined &&
  ![`nothing`, `side_ended`, `record_ended`].includes(live.playing.kind)
