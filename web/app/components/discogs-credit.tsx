/** The credit Discogs's API terms require beside its data */
export const DiscogsCredit = ({
  releaseId,
}: {
  /** The release whose page has the data, or undefined for data of many */
  releaseId: number | undefined
}) => (
  <p className='pt-4 text-sm text-muted'>
    Data provided by{` `}
    <a
      href={`https://www.discogs.com${releaseId === undefined ? `` : `/release/${releaseId}`}`}
      className='underline focus-ring'
    >
      Discogs
    </a>
    .
  </p>
)
