import type { ReactNode } from 'react'
import type { LiveState } from '../api/answers.ts'
import { timeOfDay } from '../format/format.ts'
import { lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { QUIET_BUTTON } from './classes.ts'
import { Skeleton, Spinner, Warning } from './notices.tsx'

/** What the live state last heard draws, and how the connection stands */
export const WhileHeard = ({
  skeleton,
  children,
}: {
  /** The heights of what stands in until a state is heard */
  skeleton: readonly string[]
  children: (live: LiveState, isLive: boolean) => ReactNode
}) => {
  const { connection, retry } = useConnection()
  const heard = lastHeard(connection)
  const isDown =
    connection.state === `offline` || connection.state === `stopped`
  return (
    <>
      {isDown ? (
        <Warning
          title={
            connection.state === `stopped`
              ? `Now Spinning isn’t listening`
              : `Can’t reach Now Spinning`
          }
        >
          <p>
            {heard === null ? `` : `Last updated at ${timeOfDay(heard.at)}. `}
            Trying again.
          </p>
          <button type='button' className={QUIET_BUTTON} onClick={retry}>
            Try now
          </button>
        </Warning>
      ) : null}
      {heard === null ? (
        isDown ? null : (
          <Skeleton heights={skeleton} />
        )
      ) : (
        children(heard.live, connection.state === `live`)
      )}
      {connection.state === `reconnecting` ? (
        <p className='flex items-center gap-3 text-muted'>
          <Spinner /> Reconnecting
        </p>
      ) : null}
    </>
  )
}
