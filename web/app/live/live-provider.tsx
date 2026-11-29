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
/** How long a lost stream has to be replaced before the page says so */
const LOST_GRACE_MS = 3000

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
  const losing = useRef<ReturnType<typeof setTimeout>>(undefined)

  const lose = useCallback(() => {
    losing.current ??= setTimeout(
      () => dispatch({ type: `lost` }),
      LOST_GRACE_MS,
    )
  }, [])

  const retry = useCallback(() => {
    closeStream.current()
    closeStream.current = openLiveStream({
      onHeard: live => {
        clearTimeout(losing.current)
        losing.current = undefined
        dispatch({ type: `heard`, live, at: Date.now() })
      },
      onLost: lose,
    })
  }, [lose])

  useEffect(() => {
    // A browser allows a site six connections across its tabs, so a hidden tab
    // leaves its own to the others. A suspended one would lose it anyway
    const followVisibility = () => {
      if (document.visibilityState === `visible`) {
        lose()
        retry()
      } else {
        closeStream.current()
        clearTimeout(losing.current)
        losing.current = undefined
      }
    }
    followVisibility()
    document.addEventListener(`visibilitychange`, followVisibility)
    return () => {
      document.removeEventListener(`visibilitychange`, followVisibility)
      closeStream.current()
      clearTimeout(losing.current)
      losing.current = undefined
    }
  }, [lose, retry])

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
