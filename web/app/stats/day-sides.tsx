import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import type { HistoryAnswer, SideAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { ROW } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { Note, Spinner } from '../components/notices.tsx'
import {
  addDays,
  dayFrom,
  isoDay,
  longDay,
  timeOfDay,
} from '../format/format.ts'

type Loaded = { day: string; sides: readonly SideAnswer[] | `failed` }

/** The sides played on a day, and the last day's until they load */
export const DaySides = ({ day }: { day: string }) => {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  useEffect(() => {
    let isStale = false
    const load = async () => {
      const sides = await sidesOn(day).catch(() => `failed` as const)
      if (!isStale) {
        setLoaded({ day, sides })
      }
    }
    void load()
    return () => {
      isStale = true
    }
  }, [day])
  return loaded === null ? (
    <div className='appear-late'>
      <Spinner />
    </div>
  ) : (
    <div aria-busy={loaded.day !== day} className='aria-busy:dim-late'>
      <Note title={longDay(loaded.day)}>
        <Sides sides={loaded.sides} />
      </Note>
    </div>
  )
}

const sidesOn = async (day: string): Promise<SideAnswer[]> => {
  const { days } = await fetchAnswer<HistoryAnswer>(
    `/api/history?before=${isoDay(addDays(dayFrom(day), 1))}`,
  )
  // A side that went on before midnight is heard into the day too
  return days.flatMap(({ day: begun, sides }) =>
    sides.filter(
      ({ listens }) => begun === day || listens.some(one => one.day === day),
    ),
  )
}

const Sides = ({ sides }: { sides: Loaded[`sides`] }) => {
  if (sides === `failed`) {
    return <p role='alert'>That day couldn’t be loaded.</p>
  }
  return sides.length === 0 ? (
    <p className='text-muted'>Nothing played</p>
  ) : (
    <ul>
      {sides.map(({ started_at: startedAt, side, release }) => (
        <li key={startedAt} className={ROW}>
          <Cover
            src={release?.cover_image ?? null}
            title={release?.title ?? `?`}
            className='size-11'
          />
          <span className='flex min-w-0 flex-1 flex-col'>
            {release === null ? (
              <span className='font-semibold'>Not identified</span>
            ) : (
              <Link
                to={`/collection/${release.discogs_id}`}
                className='font-semibold text-ink'
              >
                {release.title}
              </Link>
            )}
            <span className='text-muted'>
              {side === null ? `` : `Side ${side}`}
            </span>
          </span>
          <span className='font-mono text-sm text-muted'>
            {timeOfDay(startedAt)}
          </span>
        </li>
      ))}
    </ul>
  )
}
