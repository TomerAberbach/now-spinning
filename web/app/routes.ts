import { index, route } from '@react-router/dev/routes'
import type { RouteConfig } from '@react-router/dev/routes'

export default [
  index(`routes/now.tsx`),
  route(`pick`, `routes/pick.tsx`),
  route(`panel`, `routes/panel.tsx`),
  route(`history`, `routes/history.tsx`),
  route(`collection`, `routes/collection.tsx`),
  route(`collection/:id`, `routes/record.tsx`),
  route(`data`, `routes/data.tsx`),
  route(`*`, `routes/not-found.tsx`),
] satisfies RouteConfig
