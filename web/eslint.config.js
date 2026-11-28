import tomer from '@tomer/eslint-config'

export default [
  { ignores: [`app/api/answers.ts`] },
  ...tomer,
  {
    settings: {
      // Playwright doesn't use Testing Library, so its `page.getByRole` queries
      // aren't Testing Library queries
      'testing-library/utils-module': `off`,
    },
  },
  {
    // React Router reads these at build time, and e2e/ holds only Playwright
    // tests and their helpers
    files: [`app/routes.ts`, `*.config.ts`, `e2e/**`],
    rules: {
      'import/no-extraneous-dependencies': [`error`, { devDependencies: true }],
    },
  },
  {
    // The app's modules run in the browser
    files: [`app/**`],
    rules: {
      'node/no-unsupported-features/node-builtins': `off`,
    },
  },
]
