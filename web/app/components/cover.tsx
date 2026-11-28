import { useState } from 'react'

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
      loading='lazy'
      onError={() => setFailed(src)}
      className={`shrink-0 border border-line bg-fill object-cover ${className}`}
    />
  )
}
