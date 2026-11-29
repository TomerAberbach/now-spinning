import type { ReactNode } from 'react'
import { Link } from 'react-router'
import type { ReleaseInfo } from '../api/answers.ts'
import { ROW } from './classes.ts'
import { Cover } from './cover.tsx'

/** A record in a list, which opens its page */
export const ReleaseRow = ({
  release,
  children,
}: {
  release: ReleaseInfo
  children?: ReactNode
}) => (
  <li>
    <Link
      to={`/collection/${release.discogs_id}`}
      className={`${ROW} h-full focus-ring`}
    >
      <Cover
        src={release.cover_image}
        title={release.title}
        className='size-13'
      />
      <span className='flex min-w-0 flex-1 flex-col'>
        <span className='line-clamp-2 font-semibold'>{release.title}</span>
        <span className='truncate text-muted'>{release.artist}</span>
      </span>
      <span className='shrink-0 text-right text-sm text-muted tabular-nums'>
        {children}
      </span>
    </Link>
  </li>
)
