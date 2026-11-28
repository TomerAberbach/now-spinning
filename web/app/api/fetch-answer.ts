import { isRouteErrorResponse } from 'react-router'

/** Throws the response where it isn't OK, for the route's error boundary */
export const fetchAnswer = async <Answer>(
  path: string,
  init?: RequestInit,
): Promise<Answer> => {
  const response = await fetch(path, init)
  if (!response.ok) {
    // React Router hands a thrown response to the error boundary
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw response
  }
  return (await response.json()) as Answer
}

export const hasStatus = (error: unknown, status: number): boolean =>
  (isRouteErrorResponse(error) || error instanceof Response) &&
  error.status === status
