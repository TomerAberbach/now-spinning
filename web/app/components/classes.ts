export const BUTTON = `flex min-h-12 items-center justify-center rounded border-2 border-ink bg-ink px-4 text-center font-semibold text-white no-underline focus-ring disabled:border-line disabled:bg-fill disabled:text-muted data-pending:dim-late`
export const QUIET_BUTTON = `flex min-h-12 items-center justify-center rounded border-2 border-ink px-4 text-center font-semibold text-ink no-underline focus-ring disabled:border-line disabled:bg-fill disabled:text-muted data-pending:dim-late`
export const LINK = `flex min-h-11 items-center gap-1.5 text-sm font-semibold text-ink underline underline-offset-4 focus-ring`
export const CHIP = `flex min-h-11 items-center rounded-full border border-muted px-4 text-sm text-ink no-underline focus-ring data-selected:border-ink data-selected:bg-ink data-selected:text-white aria-[current=page]:border-ink aria-[current=page]:bg-ink aria-[current=page]:text-white`
/** One of a few views or ranges, of which one is always chosen */
export const SEGMENTS = `flex max-w-full self-start overflow-x-auto border border-muted bg-white`
export const SEGMENT = `flex min-h-11 items-center px-4 text-sm whitespace-nowrap text-ink no-underline focus-ring data-focus-visible:ring-inset data-selected:bg-ink data-selected:text-white aria-[current=page]:bg-ink aria-[current=page]:text-white [&:focus-visible]:ring-inset`
export const ROW = `flex min-h-14 items-center gap-3 border-b border-line py-2.5 text-ink no-underline`
export const INPUT = `min-h-12 w-full border-2 border-muted bg-white px-3.5 text-base outline-none focus:border-accent`
