import type { OriginsAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import type { Land } from '../stats/map.ts'
import { Origins } from '../stats/origins.tsx'
import { StatPage } from '../stats/stat-page.tsx'
import type { Route } from './+types/origins-stat.ts'

export const clientLoader = async () => {
  const [answer, land] = await Promise.all([
    fetchAnswer<OriginsAnswer>(`/api/stats/origins`),
    fetchAnswer<Land>(`/api/stats/land`),
  ])
  return { answer, land }
}

const OriginsStat = ({
  loaderData: { answer, land },
}: Route.ComponentProps) => (
  <StatPage slot='origins'>
    <Origins answer={answer} land={land} />
  </StatPage>
)
export default OriginsStat
