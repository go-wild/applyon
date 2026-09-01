import { useCallback, useEffect, useState } from 'react'
import type { SearchRunDto } from '../api/dto'
import { ApiError } from '../api/client'
import { vacancyApi } from '../api/vacancies'
import { searchProgressConfig } from '../config/searchProgress'

export function useSearchProgress(onProgress?: (run: SearchRunDto) => void) {
  const [run, setRun] = useState<SearchRunDto | null>(null)
  const [runId, setRunId] = useState<number | null>(null)
  const [candidateId, setCandidateId] = useState<number | null>(null)
  const [error, setError] = useState(false)
  const [starting, setStarting] = useState(false)

  useEffect(() => {
    if (!searchProgressConfig.enabled) return
    let disposed = false
    const loadLatest = async () => {
      try {
        const profile = await vacancyApi.getProfile()
        const latest = await vacancyApi.getLatestRun(profile.candidate_id)
        if (disposed) return
        setCandidateId(profile.candidate_id); setRun(latest); setRunId(latest.run_id); setError(false); onProgress?.(latest)
      } catch (reason) {
        if (disposed) return
        if (reason instanceof ApiError && reason.status === 404) { setRun(null); setRunId(null); setError(false) } else setError(true)
      }
    }
    void loadLatest()
    return () => { disposed = true }
  }, [])

  useEffect(() => {
    if (!searchProgressConfig.enabled || !runId || run?.status !== 'running') return
    let disposed = false
    const poll = async () => {
      try { const next = await vacancyApi.getRun(runId); if (!disposed) { setRun(next); setError(false); onProgress?.(next) } } catch { if (!disposed) setError(true) }
    }
    const timer = window.setInterval(() => { void poll() }, searchProgressConfig.pollingIntervalMs)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [runId, run?.status, onProgress])

  const startSearch = useCallback(async () => {
    if (starting || run?.status === 'running') return
    setStarting(true); setError(false)
    try {
      const id = candidateId ?? (await vacancyApi.getProfile()).candidate_id
      setCandidateId(id)
      const started = await vacancyApi.startRun(id)
      setRunId(started.run_id)
      setRun({ run_id: started.run_id, status: 'running', fetched_count: 0, prefiltered_count: 0, analyzed_count: 0, apply_count: 0, skip_count: 0, need_info_count: 0, show_count: 0, error_count: 0, source_checked_count: 0, search_directions_count: 0, inspected_count: 0, strong_match_count: 0, started_at: new Date().toISOString(), finished_at: null })
    } catch { setError(true) } finally { setStarting(false) }
  }, [candidateId, run?.status, starting])

  return { run, error, starting, startSearch }
}
