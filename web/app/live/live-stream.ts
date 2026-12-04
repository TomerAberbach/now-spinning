import type { LiveState } from '../api/answers.ts'

const RETRY_MS = 2000
/** Two of the server's 15 s repeats. A stream whose other end lost power ends
 * with no error */
export const SILENCE_MS = 35_000

/** Streams the live state until closed, opening a new stream 2 s after each is
 * lost. The state is null while the listening process is stopped */
export const openLiveStream = ({
  onHeard,
  onLost,
}: {
  onHeard: (live: LiveState | null) => void
  onLost: () => void
}): (() => void) => {
  let retrying: ReturnType<typeof setTimeout> | undefined
  let silence: ReturnType<typeof setTimeout> | undefined
  let close = () => {}

  const open = () => {
    const source = new EventSource(`/api/live`)
    const lose = () => {
      // A browser gives up on a stream refused with an error status, so the
      // next one isn't left to it
      close()
      onLost()
      retrying = setTimeout(open, RETRY_MS)
    }
    const awaitNext = () => {
      clearTimeout(silence)
      silence = setTimeout(lose, SILENCE_MS)
    }
    const hear = ({ data }: MessageEvent<string>) => {
      awaitNext()
      onHeard(JSON.parse(data) as LiveState | null)
    }
    source.addEventListener(`message`, hear)
    source.addEventListener(`error`, lose)
    awaitNext()
    close = () => {
      source.removeEventListener(`message`, hear)
      source.removeEventListener(`error`, lose)
      source.close()
      clearTimeout(silence)
      clearTimeout(retrying)
    }
  }

  open()
  return () => close()
}
