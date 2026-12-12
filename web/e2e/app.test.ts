import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { SLOTS } from '../app/panel/slots.ts'

// A policy violation is logged as an error, so this also proves the policy
// allows everything the pages load
test.beforeEach(({ page }) => {
  page.on(`console`, message => {
    const isRefusal = [`/api/panel/`, `/api/stats?days=none`].some(path =>
      message.location().url.includes(path),
    )
    if (message.type() === `error` && !isRefusal) {
      throw new Error(message.text())
    }
  })
  page.on(`pageerror`, error => {
    throw error
  })
})

test(`the track playing is shown live`, async ({ page }) => {
  await page.goto(`/`)

  await expect(
    page.getByRole(`heading`, { name: `Kind of Blue A1` }),
  ).toBeVisible()
  await expect(page.getByText(`Live`, { exact: true })).toBeVisible()
  const position = page.getByRole(`progressbar`)
  const before = Number(await position.getAttribute(`value`))
  await expect
    .poll(async () => Number(await position.getAttribute(`value`)))
    .toBeGreaterThan(before)
})

test(`a screen is previewed, queued and canceled`, async ({ page }) => {
  await page.goto(`/panel`)
  await page.getByRole(`button`, { name: `Decades` }).click()
  await expect(
    page.getByRole(`img`, { name: `Decades as the panel` }),
  ).toBeVisible()
  await expect(page.getByRole(`button`, { name: `Show now` })).toBeDisabled()

  await page.getByRole(`button`, { name: `Show next` }).click()
  await expect(page.getByText(`Up next: Decades`)).toBeVisible()
  await page.getByRole(`button`, { name: `Cancel` }).click()

  await expect(page.getByText(`Up next: Decades`)).toBeHidden()
})

test(`the collection is searched, filtered and opened`, async ({ page }) => {
  await page.goto(`/collection`)
  await page.getByRole(`searchbox`).fill(`bjork`)
  await expect(page.getByRole(`link`, { name: `Homogenic` })).toBeVisible()
  await expect(page.getByRole(`link`, { name: `Moanin'` })).toBeHidden()

  await page.getByRole(`searchbox`).fill(``)
  await page.getByRole(`button`, { name: `Decade` }).click()
  await page.getByRole(`button`, { name: `1950s` }).click()
  await expect(page.getByText(`2 records`)).toBeVisible()
  await page.getByRole(`link`, { name: `Moanin'` }).click()

  await expect(page.getByRole(`heading`, { name: `Moanin'` })).toBeVisible()
  await expect(page.getByText(`Bill Evans`)).toBeVisible()
})

test(`a record's data is credited to its page on Discogs`, async ({ page }) => {
  await page.goto(`/collection/1`)

  await expect(
    page.getByRole(`link`, { name: `Discogs`, exact: true }),
  ).toHaveAttribute(`href`, `https://www.discogs.com/release/1`)
})

test(`a side in the timeline opens to its tracks`, async ({ page }) => {
  await page.goto(`/history`)
  await page.getByRole(`button`, { name: `Kind of Blue` }).first().click()

  await expect(page.getByText(`Kind of Blue A1`).first()).toBeVisible()
})

test(`a day is jumped to in the timeline`, async ({ page }) => {
  await page.goto(`/history`)
  await page.getByRole(`button`, { name: `Jump to a date` }).click()
  await page
    .getByRole(`dialog`)
    .getByRole(`button`, { disabled: false, name: /\d/u })
    .first()
    .click()

  await expect(page.getByRole(`dialog`)).toBeHidden()
  await expect(page).toHaveURL(/to=\d{4}-\d\d-\d\d/u)
  await page.getByRole(`button`, { name: `Back to the newest` }).click()
  await expect(page).not.toHaveURL(/to=/u)
})

test(`the calendar offers only the days with a record on`, async ({ page }) => {
  await page.goto(`/history`)
  await page.getByRole(`button`, { name: `Jump to a date` }).click()
  await expect(
    page.getByRole(`button`, { name: `Earlier month` }),
  ).toBeVisible()
  const days = page.getByRole(`dialog`).getByRole(`gridcell`)

  await expect(
    days.getByRole(`button`, { disabled: true }).first(),
  ).toBeVisible()
})

test(`the level heard is drawn in the audio sheet`, async ({ page }) => {
  await page.goto(`/`)
  await page.getByRole(`button`, { name: `Audio` }).click()

  await expect(page.getByRole(`dialog`).getByText(`Last 60 s.`)).toBeVisible()
})

test(`a wide screen has its tabs on top and the audio beside`, async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto(`/`)

  await expect(page.getByRole(`heading`, { name: `Audio` })).toBeVisible()
  await page.getByRole(`link`, { name: `Panel` }).click()
  await expect(page).toHaveURL(/panel/u)
})

test(`suggestions are narrowed to a side's length`, async ({ page }) => {
  await page.goto(`/pick`)
  await page.getByLabel(`Time`).selectOption(`A side in 15 min`)

  await expect(page.getByText(`Side A 10:00`).first()).toBeVisible()
})

test(`suggestions are narrowed by genre`, async ({ page }) => {
  await page.goto(`/pick`)
  await page.getByLabel(`Genre or style`).selectOption(`Disco`)

  await expect(page.getByRole(`listitem`)).toHaveCount(1)
})

test(`a choice stands while its suggestions load`, async ({ page }) => {
  await page.goto(`/pick`)
  await page.route(`/api/suggestions?*`, () => {})

  await page.getByLabel(`Genre or style`).selectOption(`Disco`)

  await expect(page.getByLabel(`Genre or style`)).toHaveValue(`Disco`)
})

test(`a second choice keeps the first while its suggestions load`, async ({
  page,
}) => {
  await page.goto(`/pick`)
  await page.route(`/api/suggestions?*`, () => {})
  await page.getByLabel(`Genre or style`).selectOption(`Disco`)

  await page.getByRole(`button`, { name: `Fits this hour` }).click()

  await expect(page.getByLabel(`Genre or style`)).toHaveValue(`Disco`)
})

test(`a slow load shows that it is loading`, async ({ page }) => {
  await page.route(`/api/live`, () => {})

  await page.goto(`/panel`)

  await expect(page.getByLabel(`Loading`, { exact: true })).toBeVisible()
})

test(`the panel's picture takes its place before it loads`, async ({
  page,
}) => {
  const answered = Promise.withResolvers<undefined>()
  await page.route(`/api/panel/picture?*`, async route => {
    await answered.promise
    await route.fulfill({ status: 404, body: `` })
  })
  // The load event waits for the picture
  await page.goto(`/panel`, { waitUntil: `commit` })
  const next = page.getByRole(`button`, { name: `Show the next screen now` })
  await expect(next).toBeVisible()
  const before = await next.boundingBox()

  answered.resolve(undefined)
  await expect(page.getByText(`The record playing`)).toBeVisible()

  expect(await next.boundingBox()).toEqual(before)
})

test(`a renewal shows its progress, then its cool-off`, async ({ page }) => {
  await page.goto(`/data`)
  await page.getByRole(`button`, { name: `Fetch everything again` }).click()

  await expect(page.getByText(`1 of 5`)).toBeVisible()
  await expect(page.getByText(/Available again in/u)).toBeVisible()
})

test(`a collection fetched before the page opened is loaded once`, async ({
  page,
}) => {
  const loads = collectionLoads(page)
  await hearLive(page, collectionFetchedAt(`2026-01-01T00:00:00Z`))

  await page.goto(`/data`, { waitUntil: `networkidle` })

  await expect(page.getByText(/^Finished at/u)).toBeVisible()
  expect(loads).toHaveLength(1)
})

test(`a collection fetched while the page is open is loaded again`, async ({
  page,
}) => {
  const loads = collectionLoads(page)
  await hearLive(page, collectionFetchedAt(null))
  await page.goto(`/data`)
  await expect(page.getByText(/^Not run since/u)).toBeVisible()

  await hearLive(page, collectionFetchedAt(new Date().toISOString()))

  await expect.poll(() => loads.length).toBe(2)
})

test(`a collection fetched before the page is live is loaded again`, async ({
  page,
}) => {
  const loads = collectionLoads(page)
  await page.route(`/api/live`, route =>
    route.fulfill({ contentType: `text/event-stream`, body: `` }),
  )
  await page.goto(`/data`)
  await expect(page.getByRole(`heading`, { name: `Data` })).toBeVisible()

  await hearLive(page, collectionFetchedAt(new Date().toISOString()))

  await expect.poll(() => loads.length).toBe(2)
})

const collectionLoads = (page: Page): string[] => {
  const loads: string[] = []
  page.on(`request`, request => {
    if (request.url().endsWith(`/api/collection`)) {
      loads.push(request.url())
    }
  })
  return loads
}

const collectionFetchedAt = (at: string | null) => ({
  ...liveState(false),
  renewals: {
    collection: {
      running: null,
      last: at === null ? null : { at, error: null },
      available_at: null,
    },
  },
})

for (const path of [`/`, `/panel`, `/data`]) {
  test(`${path} says where Now Spinning can't be reached`, async ({ page }) => {
    await page.clock.install()
    await page.route(`/api/live`, route =>
      route.fulfill({ contentType: `text/event-stream`, body: `` }),
    )
    await page.goto(path)
    await expect(page.getByText(`Reconnecting`).first()).toBeVisible()

    await page.clock.runFor(11_000)

    await expect(page.getByText(`Can’t reach Now Spinning`)).toBeVisible()
    await expect(page.getByText(`Connecting`, { exact: true })).toBeHidden()
  })
}

test(`a tapped part of a chart shows the records behind it`, async ({
  page,
}) => {
  await page.goto(`/history/stats/decades`)
  await page.getByRole(`button`, { name: /^1950s/u }).click()

  await expect(page.getByRole(`link`, { name: `Kind of Blue` })).toBeVisible()
})

test(`a name is found in the connections without its accents`, async ({
  page,
}) => {
  await page.goto(`/history/stats/connections`)
  await page.getByRole(`searchbox`).fill(`bjork`)

  await expect(page.getByRole(`button`, { name: `Björk` })).toBeVisible()
})

test(`a day's sides are the server's, whatever the browser's day is`, async ({
  page,
}) => {
  await page.route(`/api/history?*`, async route => {
    const response = await route.fetch()
    const text = await response.text()
    await route.fulfill({
      response,
      body: text.replaceAll(/"started_at":"\d{4}/gu, `"started_at":"2001`),
    })
  })
  await page.goto(`/history/stats/listening`)
  await page
    .getByRole(`button`, { name: /[1-9] min$/u })
    .last()
    .click()

  await expect(page.getByRole(`link`, { name: `Kind of Blue` })).toBeVisible()
})

test(`a day's sides stay until the next day's load`, async ({ page }) => {
  await page.goto(`/history/stats/listening`)
  const days = page.getByRole(`button`, { name: /[1-9] min$/u })
  await days.last().click()
  const side = page.getByRole(`link`, { name: `Kind of Blue` })
  await expect(side).toBeVisible()
  await page.route(`/api/history?*`, () => {})

  await days.first().click()

  await expect(days.first()).toHaveAttribute(`aria-pressed`, `true`)
  await expect(side).toBeVisible()
})

test(`the days a chart counts over are chosen`, async ({ page }) => {
  await page.goto(`/history/stats/listening`)
  await page.getByRole(`radio`, { name: `Custom` }).click()
  await page.getByLabel(`From`, { exact: true }).fill(`2020-01-02`)
  await page.getByLabel(`To`, { exact: true }).fill(`2020-01-01`)
  await expect(page.getByRole(`button`, { name: `Apply` })).toBeDisabled()

  await page.keyboard.press(`Escape`)
  await page.getByRole(`radio`, { name: `30 days` }).click()

  await expect(page).toHaveURL(/days=30/u)
})

test(`a link focused from the keyboard is ringed`, async ({ page }) => {
  await page.goto(`/history`)
  await page.getByRole(`link`, { name: `Timeline` }).focus()
  await page.keyboard.press(`Tab`)

  const focused = page.getByRole(`link`, { name: `Stats` })
  await expect(focused).toBeFocused()
  await expect(focused).not.toHaveCSS(`box-shadow`, `none`)
})

test(`a range of no days offers the last year`, async ({ page }) => {
  await page.goto(`/history/stats/listening?days=none`)
  await page.getByRole(`link`, { name: `Show the last year` }).click()

  await expect(page.getByRole(`radio`, { name: `Year` })).toBeChecked()
})

for (const path of [`/nowhere`, `/history/stats/nowhere`]) {
  test(`${path}, which doesn't exist, says so`, async ({ page }) => {
    await page.goto(path)

    await expect(page.getByText(`No such page`)).toBeVisible()
  })
}

for (const path of [
  `/`,
  `/panel`,
  `/history`,
  `/collection`,
  `/collection/1`,
  `/pick`,
  `/data`,
  `/history/stats`,
  ...SLOTS.map(slot => `/history/stats/${slot}`),
]) {
  test(`${path} fits a 360 px screen`, async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 })
    await page.goto(path)
    await expect(page.getByRole(`main`)).toBeVisible()

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )

    expect(overflow).toBe(0)
  })
}

test(`a tab in the background leaves its connection to the others`, async ({
  page,
}) => {
  await page.goto(`/`)
  await expect(page.getByText(`Live`, { exact: true })).toBeVisible()
  const left = page.waitForEvent(`requestfailed`, {
    predicate: request => request.url().endsWith(`/api/live`),
  })

  await setVisibility(page, `hidden`)

  await left
})

const setVisibility = (page: Page, visibility: DocumentVisibilityState) =>
  page.evaluate(value => {
    Object.defineProperty(document, `visibilityState`, {
      configurable: true,
      value,
    })
    document.dispatchEvent(new Event(`visibilitychange`))
  }, visibility)

test(`the collection is sorted by what each record then shows`, async ({
  page,
}) => {
  await page.goto(`/collection`)

  await page.getByLabel(`Sort by`).selectOption(`Plays`)

  await expect(page.getByText(/^\d+ plays?$/u).first()).toBeVisible()
})

test(`with nothing playing, the last record is shown`, async ({ page }) => {
  await hearNothingPlaying(page)

  await page.goto(`/`)

  await expect(page.getByText(/^Last: /u)).toBeVisible()
})

test(`with nothing playing, the page stands without its history`, async ({
  page,
}) => {
  await hearNothingPlaying(page)
  await page.route(`/api/history`, () => {})

  await page.goto(`/`)

  await expect(
    page.getByRole(`link`, { name: `Pick something else` }),
  ).toBeVisible()
})

test(`a record played while the tab was hidden is the last one`, async ({
  page,
}) => {
  await page.clock.install()
  await hearNothingPlaying(page)
  await page.goto(`/`)
  await expect(page.getByText(`Last: Kind of Blue`)).toBeVisible()
  await setVisibility(page, `hidden`)
  await page.route(`/api/history`, async route => {
    const response = await route.fetch()
    const text = await response.text()
    await route.fulfill({
      response,
      body: text.replaceAll(`Kind of Blue`, `Blue Train`),
    })
  })
  await page.clock.fastForward(`40:00`)

  await setVisibility(page, `visible`)

  await expect(page.getByText(`Last: Blue Train`)).toBeVisible()
})

const hearNothingPlaying = (page: Page) =>
  hearLive(page, { ...liveState(false), playing: { kind: `nothing` } })

const hearLive = (page: Page, heard: unknown) =>
  page.route(`/api/live`, route =>
    route.fulfill({
      contentType: `text/event-stream`,
      body: `data: ${JSON.stringify(heard)}\n\n`,
    }),
  )

test(`the cover keeps its size between tracks`, async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const sizes: (number | undefined)[] = []
  for (const isBetween of [false, true]) {
    await hearLive(page, liveState(isBetween))
    await page.goto(`/`)
    const cover = page.getByRole(`main`).locator(`.aspect-square`)
    await expect(cover).toBeVisible()
    const box = await cover.boundingBox()
    sizes.push(box?.width)
  }

  expect(sizes[1]).toBe(sizes[0])
})

const liveState = (isBetween: boolean) => {
  const nowPlaying = {
    release: { discogs_id: 1, artist: `A`, title: `T`, cover_image: null },
    track: {
      side: `A`,
      position: `A1`,
      index: 0,
      title: `One`,
      duration_ms: 60_000,
    },
    play_offset_ms: 0,
    fingerprint_id: null,
    title_similarity: null,
    next_track: null,
    settled: true,
  }
  return {
    audio: {
      turntable: `playing`,
      level_dbfs: null,
      floor_dbfs: null,
      levels: [],
      dropped_blocks: 0,
      identify: `accepted`,
      not_in_collection: null,
    },
    playing: isBetween
      ? { kind: `between_tracks`, after: nowPlaying, side_ended: false }
      : {
          kind: `track`,
          now_playing: nowPlaying,
          started_at: new Date().toISOString(),
        },
    panel: null,
    renewals: {},
  }
}
