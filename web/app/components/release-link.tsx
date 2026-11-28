import { Link } from 'react-router'
import { Cover } from './cover.tsx'

/** A record on its own, which opens its page */
export const ReleaseLink = ({
  release,
}: {
  release: {
    discogs_id: number
    title: string
    artist: string | null
    cover_image: string | null
  }
}) => (
  <Link
    to={`/collection/${release.discogs_id}`}
    className='flex items-center gap-3 text-ink no-underline'
  >
    <Cover
      src={release.cover_image}
      title={release.title}
      className='size-18'
    />
    <span className='flex min-w-0 flex-col gap-1'>
      <span className='font-display text-2xl'>{release.title}</span>
      <span className='text-muted'>{release.artist}</span>
    </span>
  </Link>
)
