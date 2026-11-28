import type { ConnectionsAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { Connections } from '../stats/connections.tsx'
import { StatPage } from '../stats/stat-page.tsx'
import type { Route } from './+types/connections-stat.ts'

export const clientLoader = () =>
  fetchAnswer<ConnectionsAnswer>(`/api/stats/connections`)

const ConnectionsStat = ({ loaderData }: Route.ComponentProps) => (
  <StatPage slot='connections'>
    <Connections answer={loaderData} />
  </StatPage>
)
export default ConnectionsStat
