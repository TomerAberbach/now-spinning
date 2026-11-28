import { useEffect, useState } from 'react'
import type {
  HistoryAnswer,
  ReleaseInfo,
  SideAnswer,
  SuggestionsAnswer,
} from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'

type Idle = { last: SideAnswer | null; suggested: ReleaseInfo | null }

/** What was last played and what to put on, null until it is known */
export const useIdle = (): Idle | null => {
  const [idle, setIdle] = useState<Idle | null>(null)
  useEffect(() => {
    const aborting = new AbortController()
    const load = async () => {
      try {
        const loaded = await loadIdle(aborting.signal)
        setIdle(loaded)
      } catch {
        // The page stands without it
      }
    }
    void load()
    return () => aborting.abort()
  }, [])
  return idle
}

const loadIdle = async (signal: AbortSignal): Promise<Idle> => {
  const { days } = await fetchAnswer<HistoryAnswer>(`/api/history`, { signal })
  const sides = days.flatMap(({ sides: ofDay }) => ofDay)
  const last =
    sides.find(({ discogs_id: id, title }) => id !== null && title !== null) ??
    null
  // One since sold isn't there to put on
  if (last?.suggested?.in_collection) {
    return { last, suggested: last.suggested }
  }
  const after = last === null ? `` : `?after=${last.discogs_id}`
  const { suggestions } = await fetchAnswer<SuggestionsAnswer>(
    `/api/suggestions${after}`,
    { signal },
  )
  return { last, suggested: suggestions[0] ?? null }
}
