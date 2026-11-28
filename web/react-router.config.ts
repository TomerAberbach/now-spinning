import { cp, rm } from 'node:fs/promises'
import type { Config } from '@react-router/dev/config'

const PACKAGE_STATIC = `../now_spinning/web/static`

export default {
  ssr: false,
  buildEnd: async ({ reactRouterConfig }) => {
    await rm(PACKAGE_STATIC, { recursive: true, force: true })
    await cp(`${reactRouterConfig.buildDirectory}/client`, PACKAGE_STATIC, {
      recursive: true,
    })
  },
} satisfies Config
