import type { ReactNode } from 'react'
import { Link } from 'react-router'
import type { ReleaseStats } from '../api/answers.ts'
import { ROW } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { Note } from '../components/notices.tsx'

export const Headline = ({ children }: { children: ReactNode }) => (
  <h2 className='font-serif text-2xl'>{children}</h2>
)

/** The fill of each shade, from none to the most */
export const FILLS = [
  `fill-white`,
  `fill-line`,
  `fill-shade-2`,
  `fill-shade-5`,
  `fill-ink`,
] as const

/** What the shades run from and to */
export const Key = ({ least, most }: { least: string; most: string }) => (
  <p className='flex items-center gap-2 text-sm text-muted'>
    {least}
    <svg aria-hidden viewBox='0 0 80 16' className='h-4 w-20 stroke-muted'>
      {FILLS.map((fill, at) => (
        <rect
          key={fill}
          x={at * 16 + 1}
          y='1'
          width='13'
          height='13'
          className={fill}
        />
      ))}
    </svg>
    {most}
  </p>
)

/** What a tapped part of a chart stands for, and the records behind it */
export const Behind = ({
  title,
  releases,
  amount,
}: {
  title: string
  releases: readonly ReleaseStats[]
  amount: (release: ReleaseStats) => string
}) => (
  <Note title={title}>
    {releases.length === 0 ? (
      <p className='text-muted'>No record in the collection</p>
    ) : (
      <ul>
        {releases.map(release => (
          <li key={release.discogs_id}>
            <Link to={`/collection/${release.discogs_id}`} className={ROW}>
              <Cover
                src={release.cover_image}
                title={release.title}
                className='size-11'
              />
              <span className='min-w-0 flex-1'>{release.title}</span>
              <span className='font-mono text-sm text-muted'>
                {amount(release)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    )}
  </Note>
)

export const Bar = ({ share }: { share: number }) => (
  <svg
    aria-hidden
    viewBox='0 0 100 2'
    preserveAspectRatio='none'
    className='h-1.5 w-full'
  >
    <rect width='100' height='2' className='fill-line' />
    <rect width={100 * share} height='2' className='fill-ink' />
  </svg>
)

/** Makes a chart's part a button for a finger, a mouse or the keyboard */
export const partProps = (
  label: string,
  isSelected: boolean,
  onSelect: () => void,
) =>
  ({
    role: `button`,
    tabIndex: 0,
    'aria-label': label,
    'aria-pressed': isSelected,
    onClick: onSelect,
    onKeyDown: (event: React.KeyboardEvent) => {
      if (event.key === `Enter` || event.key === ` `) {
        event.preventDefault()
        onSelect()
      }
    },
    className: `cursor-pointer outline-none focus-visible:stroke-accent focus-visible:[stroke-width:3]`,
  }) as const
