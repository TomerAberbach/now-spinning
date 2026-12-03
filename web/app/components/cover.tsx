import { useState } from 'react'

/** The covers loaded, which the browser can draw again at once */
const loaded = new Set<string>()

/** A cover from Discogs, or the title where there is none to load */
export const Cover = ({
  src,
  title,
  className,
}: {
  src: string | null
  title: string
  className: string
}) => {
  const [failed, setFailed] = useState<string | null>(null)
  return src === null || src === failed ? (
    <div
      aria-hidden
      className={`flex shrink-0 items-center justify-center overflow-hidden border border-line bg-fill p-1 text-center font-mono text-xs break-words text-muted ${className}`}
    >
      {title}
    </div>
  ) : (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- A load failure is no interaction
    <img
      src={src}
      alt=''
      // A lazy image is blank for a frame even where it is cached
      loading={loaded.has(src) ? `eager` : `lazy`}
      decoding={loaded.has(src) ? `sync` : `auto`}
      onLoad={() => loaded.add(src)}
      onError={() => setFailed(src)}
      className={`shrink-0 fill-late border border-line object-cover ${className}`}
    />
  )
}
