import { useSearchParams } from 'react-router'
import type { ShouldRevalidateFunctionArgs } from 'react-router'

/** Sets one parameter of the page's address, or drops it for null */
export const useSetParam = (): ((
  name: string,
  value: string | null,
) => void) => {
  const [, setParams] = useSearchParams()
  return (name, value) =>
    setParams(
      previous => {
        const next = new URLSearchParams(previous)
        if (value === null) {
          next.delete(name)
        } else {
          next.set(name, value)
        }
        return next
      },
      { replace: true },
    )
}

/** For a route whose loader ignores the page's parameters */
export const shouldRevalidate = ({
  currentUrl,
  nextUrl,
  defaultShouldRevalidate,
}: ShouldRevalidateFunctionArgs): boolean =>
  (currentUrl.pathname !== nextUrl.pathname ||
    currentUrl.search === nextUrl.search) &&
  defaultShouldRevalidate
