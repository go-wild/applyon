import type { SearchRunDto } from '../api/dto'
import { copy } from '../config/copy'

export function SearchProgress({ run, error }: { run: SearchRunDto | null; error: boolean }) {
  if (error) return <section className="search-progress search-progress-error" role="status"><strong>{copy.searchProgressError}</strong></section>
  if (!run) return null
  const passed = Math.max(0, run.fetched_count - run.prefiltered_count)
  const progress = passed ? Math.min(100, Math.round((run.analyzed_count / passed) * 100)) : 0
  return <section className={`search-progress search-progress-${run.status}`} role="status">
    <div className="search-progress-heading"><strong>{run.status === 'failed' ? copy.searchFailed : run.status === 'done' ? copy.searchFinished : copy.searchInProgress}</strong><span>{run.analyzed_count} / {passed}</span></div>
    <div className="search-progress-bar" aria-label={`${progress}%`}><span style={{ width: `${progress}%` }} /></div>
    <div className="search-progress-summary">{copy.searchFound}: {run.fetched_count} · {copy.searchFiltered}: {run.prefiltered_count}<br />{copy.searchAnalyzed}: {run.analyzed_count} {copy.searchOf} {passed}</div>
    <div className="search-progress-stats"><span>{copy.searchSuitable}: <b>{run.show_count}</b></span><span>{copy.searchApply}: <b>{run.apply_count}</b></span><span>{copy.searchSkip}: <b>{run.skip_count}</b></span><span>{copy.searchNeedInfo}: <b>{run.need_info_count}</b></span><span>{copy.searchErrors}: <b>{run.error_count}</b></span></div>
    {run.status === 'done' && <strong className="search-progress-result">{copy.searchSuitableJobs}: {run.show_count}</strong>}
    {run.status === 'failed' && <p>{copy.searchFailedHint}</p>}
  </section>
}
