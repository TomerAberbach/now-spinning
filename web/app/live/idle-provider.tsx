import { createContext, use, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import type {
  HistoryAnswer,
  ReleaseInfo,
  SuggestionsAnswer,
} from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { isPlaying, lastHeard } from './connection.ts'
import { useConnection } from './live-provider.tsx'

type Idle = {
  last: { day: string; release: ReleaseInfo } | null
  suggested: ReleaseInfo | null
}

const UNKNOWN: Idle = { last: null, suggested: null }
const TIMEOUT_MS = 2000

const IdleContext = createContext<Idle | null>(null)

/** What was last played and what to put on, null until it is known */
export const useIdle = (): Idle | null => use(IdleContext)

/** Loads what a page shows with nothing playing before that page is opened */
export const IdleProvider = ({ children }: { children: ReactNode }) => {
  const { connection } = useConnection()
  const heard = lastHeard(connection)
  const live = heard?.live
  const since = heard?.since
  const isRecordOn = isPlaying(live)
  const ended = isRecordOn ? undefined : live?.playing.kind
  const [idle, setIdle] = useState<Idle | null>(null)
  if (isRecordOn && idle !== null) {
    // The record playing is the last one by the time it ends
    setIdle(null)
  }
  useEffect(() => {
    if (ended === undefined) {
      return
    }
    const aborting = new AbortController()
    const load = async () => {
      const loaded = await loadIdle(aborting.signal).catch(() => null)
      if (!aborting.signal.aborted) {
        setIdle(previous => loaded ?? previous ?? UNKNOWN)
      }
    }
    void load()
    return () => aborting.abort()
    // A record may have played before it was heard again
  }, [ended, since])
  return <IdleContext value={idle}>{children}</IdleContext>
}

const loadIdle = async (aborted: AbortSignal): Promise<Idle> => {
  const { days } = await fetchAnswer<HistoryAnswer>(`/api/history`, {
    signal: withTimeout(aborted),
  })
  const [last = null] = days.flatMap(({ day, sides }) =>
    sides.flatMap(({ release, suggested }) =>
      release === null ? [] : { day, release, suggested },
    ),
  )
  // One since sold isn't there to put on
  if (last?.suggested?.in_collection) {
    return { last, suggested: last.suggested.release }
  }
  const after = last === null ? `` : `?after=${last.release.discogs_id}`
  const suggestions = await fetchAnswer<SuggestionsAnswer>(
    `/api/suggestions${after}`,
    { signal: withTimeout(aborted) },
  ).catch(() => null)
  return { last, suggested: suggestions?.suggestions[0] ?? null }
}

const withTimeout = (aborted: AbortSignal): AbortSignal =>
  AbortSignal.any([aborted, AbortSignal.timeout(TIMEOUT_MS)])
