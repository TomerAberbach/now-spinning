import { useState } from 'react'
import { ToggleButton, ToggleButtonGroup } from 'react-aria-components'
import { Link } from 'react-router'
import type { RangeStatsAnswer, ReleaseStats } from '../api/answers.ts'
import { Empty } from '../components/notices.tsx'
import { ReleaseRow } from '../components/release-row.tsx'
import {
  addDays,
  counted,
  dayFrom,
  dayOf,
  isoDay,
  longDay,
  minutesText,
} from '../format/format.ts'
import { DaySides } from './day-sides.tsx'
import { hourPath, shadeOf, streamBands } from './geometry.ts'
import { Bar, Behind, FILLS, Headline, Key, partProps } from './parts.tsx'

type Props = { stats: RangeStatsAnswer }

const CELL = 18
const STEP = CELL + 3
/** The height of the months' names */
const MONTHS = 18
const MONTH = new Intl.DateTimeFormat(undefined, { month: `short` })

export const Listening = ({ stats }: Props) => {
  const [tapped, setTapped] = useState<string | null>(null)
  const { day_seconds: daySeconds } = stats
  const most = Math.max(...daySeconds)
  const first = dayFrom(stats.first)
  // Weeks run from Monday
  const offset = (first.getDay() + 6) % 7
  const weeks = Math.ceil((daySeconds.length + offset) / 7)
  return (
    <>
      <Headline>
        {counted(daySeconds.filter(Boolean).length, `day`)} with a record on
      </Headline>
      <div className='overflow-x-auto'>
        <svg
          width={weeks * STEP}
          height={7 * STEP + MONTHS}
          className='max-w-none stroke-line'
        >
          <title>A cell a day, darker the longer a record was on</title>
          {daySeconds.map((_, at) => {
            const date = addDays(first, at)
            return date.getDate() === 1 ? (
              <text
                key={isoDay(date)}
                x={Math.floor((at + offset) / 7) * STEP + 1}
                y='11'
                className='fill-muted stroke-none text-xs'
              >
                {MONTH.format(date)}
              </text>
            ) : null
          })}
          {daySeconds.map((seconds, at) => {
            const day = isoDay(addDays(first, at))
            return (
              <rect
                key={day}
                x={Math.floor((at + offset) / 7) * STEP + 1}
                y={((at + offset) % 7) * STEP + 1 + MONTHS}
                width={CELL}
                height={CELL}
                {...partProps(
                  `${longDay(day)}, ${minutesText(seconds / 60)}`,
                  tapped === day,
                  () => setTapped(day),
                )}
                className={`cursor-pointer outline-none ${FILLS[shadeOf(seconds, most)]} ${tapped === day ? `stroke-accent [stroke-width:3]` : `focus-visible:stroke-accent`}`}
              />
            )
          })}
        </svg>
      </div>
      <Key least='No record' most={minutesText(most / 60)} />
      {tapped === null ? null : <DaySides key={tapped} day={tapped} />}
    </>
  )
}

export const Distance = ({ stats }: Props) => {
  const played = stats.releases
    .filter(release => release.groove_km > 0)
    .toSorted((left, right) => right.groove_km - left.groove_km)
  const farthest = played[0]?.groove_km ?? 1
  return (
    <>
      <p className='font-display text-3xl'>{stats.groove} of groove</p>
      <p className='text-muted'>
        {stats.turns.toLocaleString()} turns of the platter
      </p>
      <h3 className='font-display text-2xl'>By record</h3>
      <ul>
        {played.map(release => (
          <li key={release.discogs_id}>
            <Link
              to={`/collection/${release.discogs_id}`}
              className='flex flex-col gap-1.5 py-2 text-ink no-underline'
            >
              <span className='flex justify-between gap-3'>
                <span className='min-w-0'>{release.title}</span>
                <span className='font-mono text-sm whitespace-nowrap text-muted'>
                  {release.groove}
                </span>
              </span>
              <Bar share={release.groove_km / farthest} />
            </Link>
          </li>
        ))}
      </ul>
    </>
  )
}

export const Clock = ({ stats }: Props) => {
  const [tapped, setTapped] = useState<number | null>(null)
  const { hour_seconds: hourSeconds } = stats
  const most = Math.max(...hourSeconds)
  return (
    <>
      <Headline>Busiest {hourSpan(hourSeconds.indexOf(most))}</Headline>
      <svg
        viewBox='-165 -165 330 330'
        className='w-full max-w-80 self-center stroke-muted'
      >
        <title>
          A ring of the hours from midnight, inside a ring of the hours from
          noon
        </title>
        {hourSeconds.map((seconds, hour) => (
          <path
            key={hourSpan(hour)}
            d={hourPath(hour)}
            {...partProps(
              `${hourSpan(hour)}, ${minutesText(seconds / 60)}`,
              tapped === hour,
              () => setTapped(hour),
            )}
            className={`cursor-pointer outline-none ${FILLS[shadeOf(seconds, most)]} ${tapped === hour ? `stroke-accent [stroke-width:4]` : `focus-visible:stroke-accent`}`}
          />
        ))}
        {[12, 3, 6, 9].map((hour, quarter) => (
          <text
            key={hour}
            x={[0, 153, 0, -153][quarter]}
            y={[-149, 5, 160, 5][quarter]}
            textAnchor='middle'
            className='fill-muted stroke-none text-sm'
          >
            {hour}
          </text>
        ))}
      </svg>
      <p className='text-center text-muted'>Morning inside, evening outside</p>
      <Key least='No record' most={minutesText(most / 60)} />
      {tapped === null ? null : (
        <Behind
          title={`${hourSpan(tapped)} · ${minutesText((hourSeconds[tapped] ?? 0) / 60)}`}
          releases={mostFirst(
            stats.releases,
            ({ hour_seconds: hours }) => hours[tapped] ?? 0,
          )}
          amount={({ hour_seconds: hours }) =>
            minutesText((hours[tapped] ?? 0) / 60)
          }
        />
      )}
    </>
  )
}

const hourSpan = (hour: number): string => {
  const format = new Intl.DateTimeFormat(undefined, { hour: `numeric` })
  return `${format.format(new Date(2000, 0, 1, hour))} to ${format.format(new Date(2000, 0, 1, hour + 1))}`
}

export const Decades = ({ stats }: Props) => {
  const [tapped, setTapped] = useState<number | null>(null)
  const { decades } = stats
  const most = Math.max(...decades.map(({ seconds }) => seconds))
  const top = decades.find(({ seconds }) => seconds === most)
  const tappedSeconds =
    decades.find(({ decade }) => decade === tapped)?.seconds ?? 0
  if (top === undefined) {
    return <Empty title='No record played has a year' />
  }
  return (
    <>
      <Headline>More of the {top.decade}s than any other decade</Headline>
      <svg
        viewBox={`0 0 ${decades.length * 40} 200`}
        className='max-h-72 w-full'
      >
        <title>A bar a decade, higher the longer it was listened to</title>
        {decades.map(({ decade, seconds }, at) => {
          const height = (170 * seconds) / most
          const label = `${decade}s, ${minutesText(seconds / 60)}`
          return (
            <g
              key={decade}
              {...partProps(label, tapped === decade, () => setTapped(decade))}
            >
              {/* Takes a tap above a short bar */}
              <rect
                x={at * 40}
                width='40'
                height='200'
                className='fill-transparent'
              />
              <rect
                x={at * 40 + 4}
                y={180 - height}
                width='32'
                height={height}
                className={tapped === decade ? `fill-accent` : `fill-muted`}
              />
              <text
                x={at * 40 + 20}
                y='196'
                textAnchor='middle'
                className='fill-ink font-mono text-xs'
              >
                {`’${String(decade % 100).padStart(2, `0`)}s`}
              </text>
            </g>
          )
        })}
      </svg>
      {tapped === null ? null : (
        <Behind
          title={`${tapped}s · ${minutesText(tappedSeconds / 60)}`}
          releases={mostFirst(
            stats.releases.filter(
              ({ original_year: year }) =>
                year !== null && Math.floor(year / 10) * 10 === tapped,
            ),
            ({ seconds }) => seconds,
          )}
          amount={({ seconds }) => minutesText(seconds / 60)}
        />
      )}
    </>
  )
}

const COLUMNS = 8

export const CollectionGrid = ({ stats }: Props) => {
  const [tapped, setTapped] = useState<ReleaseStats | null>(null)
  const { releases } = stats
  const most = Math.max(...releases.map(({ plays }) => plays))
  return (
    <>
      <Headline>
        {releases.filter(({ plays }) => plays > 0).length} of{` `}
        {counted(releases.length, `record`)} played
      </Headline>
      <Key least='No play' most={counted(most, `play`)} />
      {tapped === null ? null : (
        <Behind
          title={tapped.title}
          releases={[tapped]}
          amount={({ plays }) => counted(plays, `play`)}
        />
      )}
      <svg
        viewBox={`0 0 ${COLUMNS * 40} ${Math.ceil(releases.length / COLUMNS) * 40}`}
        className='w-full max-w-lg stroke-line'
      >
        <title>A cell a record, darker the more it was played</title>
        {releases.map((release, at) => (
          <rect
            key={release.discogs_id}
            x={(at % COLUMNS) * 40 + 3}
            y={Math.floor(at / COLUMNS) * 40 + 3}
            width='34'
            height='34'
            {...partProps(
              `${release.title}, ${counted(release.plays, `play`)}`,
              tapped === release,
              () => setTapped(release),
            )}
            className={`cursor-pointer outline-none ${FILLS[shadeOf(release.plays, most)]} ${tapped === release ? `stroke-accent [stroke-width:4]` : `focus-visible:stroke-accent`}`}
          />
        ))}
      </svg>
    </>
  )
}

const BAND_FILLS = [
  `fill-ink`,
  `fill-shade-2`,
  `fill-shade-5`,
  `fill-line`,
  `fill-shade-4`,
  `fill-shade-3`,
] as const

export const Genres = ({ stats }: Props) => {
  const shown = stats.genres.slice(0, BAND_FILLS.length)
  const [on, setOn] = useState(() => new Set(shown.map(({ genre }) => genre)))
  const [tapped, setTapped] = useState<string | null>(null)
  const bands = streamBands(
    shown
      .filter(({ genre }) => on.has(genre))
      .map(({ genre, week_seconds: values }) => ({ name: genre, values })),
    350,
    220,
  )
  const [first] = shown
  if (first === undefined) {
    return <Empty title='No record played has a genre' />
  }
  return (
    <>
      <Headline>{first.genre} most of all</Headline>
      <svg viewBox='0 0 350 220' className='w-full'>
        <title>
          A band a genre, wider in the weeks it was listened to longer
        </title>
        {bands.map(({ name, path }) => (
          <path
            key={name}
            d={path}
            {...partProps(name, tapped === name, () => setTapped(name))}
            className={`cursor-pointer outline-none focus-visible:stroke-accent ${tapped === name ? `fill-accent` : BAND_FILLS[shown.findIndex(({ genre }) => genre === name)]}`}
          />
        ))}
      </svg>
      <p className='flex justify-between text-sm text-muted'>
        <span>{dayOf(dayFrom(stats.first))}</span>
        <span>{dayOf(dayFrom(stats.last))}</span>
      </p>
      <ToggleButtonGroup
        aria-label='Genres drawn'
        selectionMode='multiple'
        disallowEmptySelection
        selectedKeys={on}
        onSelectionChange={keys => setOn(new Set([...keys].map(String)))}
        className='flex flex-wrap gap-2'
      >
        {shown.map(({ genre }) => (
          <ToggleButton
            key={genre}
            id={genre}
            className='group flex min-h-11 items-center gap-2 rounded-full border border-line px-4 text-sm text-muted line-through focus-ring data-selected:border-ink data-selected:bg-white data-selected:text-ink data-selected:no-underline'
          >
            <svg
              aria-hidden
              className='size-3.5 opacity-25 group-data-selected:opacity-100'
            >
              <rect
                width='100%'
                height='100%'
                className={`stroke-ink ${tapped === genre ? `fill-accent` : BAND_FILLS[shown.findIndex(one => one.genre === genre)]}`}
              />
            </svg>
            {genre}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {tapped === null ? null : (
        <Behind
          title={tapped}
          releases={mostFirst(
            stats.releases.filter(({ genres }) => genres.includes(tapped)),
            ({ seconds }) => seconds,
          )}
          amount={({ seconds }) => minutesText(seconds / 60)}
        />
      )}
    </>
  )
}

export const MostPlayed = ({ stats }: Props) => {
  const played = stats.releases.filter(({ plays }) => plays > 0)
  return (
    <>
      <Headline>
        {counted(played.length, `record`)},{` `}
        {counted(
          played.reduce((sum, { plays }) => sum + plays, 0),
          `play`,
        )}
      </Headline>
      <ol>
        {played.map(release => (
          <ReleaseRow key={release.discogs_id} release={release}>
            {counted(release.plays, `play`)}
          </ReleaseRow>
        ))}
      </ol>
    </>
  )
}

/** The releases with any of an amount, the most first */
const mostFirst = (
  releases: readonly ReleaseStats[],
  amount: (release: ReleaseStats) => number,
): ReleaseStats[] =>
  releases
    .filter(release => amount(release) > 0)
    .toSorted((left, right) => amount(right) - amount(left))
