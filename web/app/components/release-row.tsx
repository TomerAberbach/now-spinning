import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { ROW } from './classes.ts'
import { Cover } from './cover.tsx'

/** A record in a list, which opens its page */
export const ReleaseRow = ({
  release,
  children,
}: {
  release: {
    discogs_id: number
    title: string
    artist: string | null
    cover_image: string | null
  }
  children?: ReactNode
}) => (
  <li>
    <Link to={`/collection/${release.discogs_id}`} className={ROW}>
      <Cover
        src={release.cover_image}
        title={release.title}
        className='size-13'
      />
      <span className='flex min-w-0 flex-1 flex-col'>
        <span className='font-semibold'>{release.title}</span>
        <span className='text-muted'>{release.artist}</span>
      </span>
      <span className='font-mono text-sm text-muted'>{children}</span>
    </Link>
  </li>
)
