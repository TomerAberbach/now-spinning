import { index, route } from '@react-router/dev/routes'
import type { RouteConfig } from '@react-router/dev/routes'

export default [
  index(`routes/now.tsx`),
  route(`pick`, `routes/pick.tsx`),
  route(`panel`, `routes/panel.tsx`),
  route(`history`, `routes/history.tsx`),
  route(`history/stats`, `routes/stats.tsx`),
  route(`history/stats/connections`, `routes/connections-stat.tsx`),
  route(`history/stats/trace`, `routes/trace-stat.tsx`),
  route(`history/stats/origins`, `routes/origins-stat.tsx`),
  route(`history/stats/:slot`, `routes/stat.tsx`),
  route(`collection`, `routes/collection.tsx`),
  route(`collection/:id`, `routes/record.tsx`),
  route(`data`, `routes/data.tsx`),
  route(`*`, `routes/not-found.tsx`),
] satisfies RouteConfig
