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

/** The sides played on a day */
export const DaySides = ({ day }: { day: string }) => {
  const [sides, setSides] = useState<
    readonly SideAnswer[] | `loading` | `failed`
  >(`loading`)
  useEffect(() => {
    let isStale = false
    const load = async () => {
      try {
        const { days } = await fetchAnswer<HistoryAnswer>(
          `/api/history?before=${isoDay(addDays(dayFrom(day), 1))}`,
        )
        if (!isStale) {
          // A side that went on before midnight is heard into the day too
          setSides(
            days.flatMap(({ day: begun, sides: ofDay }) =>
              ofDay.filter(
                ({ listens }) =>
                  begun === day || listens.some(one => one.day === day),
              ),
            ),
          )
        }
      } catch {
        if (!isStale) {
          setSides(`failed`)
        }
      }
    }
    void load()
    return () => {
      isStale = true
    }
  }, [day])
  return (
    <Note title={longDay(day)}>
      <Sides sides={sides} />
    </Note>
  )
}

const Sides = ({
  sides,
}: {
  sides: readonly SideAnswer[] | `loading` | `failed`
}) => {
  if (sides === `loading`) {
    return <Spinner />
  }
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
