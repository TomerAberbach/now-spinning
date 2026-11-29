import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
} from 'react'
import type { ReactNode } from 'react'
import { connectionAfter } from './connection.ts'
import type { Connection } from './connection.ts'
import { openLiveStream } from './live-stream.ts'

const OVERDUE_MS = 10_000
/** How long a page is away before what it shows may be old */
const STALE_MS = 20_000

type LiveContextValue = { connection: Connection; retry: () => void }

const LiveContext = createContext<LiveContextValue>({
  connection: { state: `connecting` },
  retry: () => {},
})

export const useConnection = (): LiveContextValue => use(LiveContext)

/** Keeps one stream of the live state open for every page */
export const LiveProvider = ({ children }: { children: ReactNode }) => {
  const [connection, dispatch] = useReducer(connectionAfter, {
    state: `connecting`,
  })
  const closeStream = useRef(() => {})

  const retry = useCallback(() => {
    closeStream.current()
    closeStream.current = openLiveStream({
      onHeard: live => {
        dispatch({ type: `heard`, live, at: Date.now() })
      },
      onLost: () => dispatch({ type: `lost` }),
    })
  }, [])

  useEffect(() => {
    // A phone suspends a page in the background without an error
    let leftAt = Date.now()
    const retryOnReturn = () => {
      if (document.visibilityState === `hidden`) {
        leftAt = Date.now()
        return
      }
      if (Date.now() - leftAt > STALE_MS) {
        dispatch({ type: `lost` })
      }
      retry()
    }
    retry()
    document.addEventListener(`visibilitychange`, retryOnReturn)
    return () => {
      document.removeEventListener(`visibilitychange`, retryOnReturn)
      closeStream.current()
    }
  }, [retry])

  const isLost =
    connection.state === `reconnecting` || connection.state === `connecting`
  useEffect(() => {
    if (!isLost) {
      return
    }
    const overdue = setTimeout(() => dispatch({ type: `overdue` }), OVERDUE_MS)
    return () => clearTimeout(overdue)
  }, [isLost])

  const value = useMemo(() => ({ connection, retry }), [connection, retry])
  return <LiveContext value={value}>{children}</LiveContext>
}
