import { useEffect, useState } from 'react'

/** The time, moving on once a second where `isRunning` */
export const useNow = (isRunning = true): number => {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!isRunning) {
      return
    }
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [isRunning])
  return now
}
