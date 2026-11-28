import { useSyncExternalStore } from 'react'

/** As wide as Tailwind's `lg` */
const WIDE = `(min-width: 64rem)`

const subscribe = (onChange: () => void): (() => void) => {
  const query = matchMedia(WIDE)
  query.addEventListener(`change`, onChange)
  return () => query.removeEventListener(`change`, onChange)
}

export const useIsWide = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => matchMedia(WIDE).matches,
    () => false,
  )
