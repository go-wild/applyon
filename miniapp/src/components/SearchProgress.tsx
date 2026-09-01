import type { SearchRunDto } from '../api/dto'
import { copy } from '../config/copy'

export function SearchProgress({ run, error }: { run: SearchRunDto | null; error: boolean }) {
  if (error) return <section className="search-progress search-progress-error" role="status"><strong>{copy.searchProgressError}</strong></section>
  if (!run) return null
  const progress = run.status === 'done' || run.status === 'failed' ? 100 : 35
  return <section className={`search-progress search-progress-${run.status}`} role="status">
    <div className="search-progress-heading"><strong>{run.status === 'failed' ? copy.searchFailed : run.status === 'done' ? copy.searchFinished : copy.searchInProgress}</strong><span>{run.strong_match_count}</span></div>
    <div className="search-progress-bar" aria-label={`${progress}%`}><span style={{ width: `${progress}%` }} /></div>
    <div className="search-progress-summary">{copy.searchSourcesChecked}: {run.source_checked_count} · {copy.searchDirections}: {run.search_directions_count}<br />{copy.searchInspected}: {run.inspected_count} · {copy.searchStrongMatches}: {run.strong_match_count}</div>
    <div className="search-progress-stats"><span>{copy.searchStrongMatches}: <b>{run.strong_match_count}</b></span><span>{copy.searchErrors}: <b>{run.error_count}</b></span></div>
    {run.status === 'done' && <strong className="search-progress-result">{copy.searchSuitableJobs}: {run.show_count}</strong>}
    {run.status === 'failed' && <p>{copy.searchFailedHint}</p>}
  </section>
}
