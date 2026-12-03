import { useLocation, useNavigation, useSearchParams } from 'react-router'
import type { ShouldRevalidateFunctionArgs } from 'react-router'

/** The page's parameters as last chosen, before their data has loaded, and what
 * changes those given, dropping a null one */
export const useChosenParams = (): [
  params: URLSearchParams,
  changeParams: (changes: Record<string, string | null>) => void,
] => {
  const { pathname, search } = useLocation()
  const { location: next } = useNavigation()
  const [, setParams] = useSearchParams()
  const params = new URLSearchParams(
    next?.pathname === pathname ? next.search : search,
  )
  return [
    params,
    changes => {
      const changed = new URLSearchParams(params)
      for (const [name, value] of Object.entries(changes)) {
        if (value === null) {
          changed.delete(name)
        } else {
          changed.set(name, value)
        }
      }
      // Synchronous, so a control never shows its old value again
      setParams(changed, { replace: true, flushSync: true })
    },
  ]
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
