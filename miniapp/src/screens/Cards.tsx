import { useEffect, useRef, useState } from 'react'
import { copy } from '../config/copy'
import { actionFromSwipe, swipeConfig } from '../config/swipe'
import type { SearchRunDto } from '../api/dto'
import type { ActionId, VacancyViewModel } from '../domain/models'
import { VacancyCard } from '../components/VacancyCard'
import { SearchProgress } from '../components/SearchProgress'

type CardsProps = {
  vacancies: VacancyViewModel[]
  onAction: (type: ActionId, payload?: unknown) => void
  onDetails: (v: VacancyViewModel) => void
  canUndo: boolean
  favoriteIds: Set<number>
  searchRun: SearchRunDto | null
  searchError: boolean
  starting: boolean
  onStartSearch: () => void | Promise<void>
  onNavigateProfile: () => void
}

export function Cards({ vacancies, onAction, onDetails, canUndo, favoriteIds, searchRun, searchError, starting, onStartSearch, onNavigateProfile }: CardsProps) {
  const [drag, setDrag] = useState(0)
  const start = useRef<number | null>(null)
  const swiped = useRef(false)
  const current = vacancies[0]
  const isRunning = searchRun?.status === 'running' || starting

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'ArrowLeft') onAction('DISLIKE')
      if (event.key === 'ArrowRight') onAction('OPEN_APPLY_CONFIRMATION')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onAction])

  const end = () => {
    if (Math.abs(drag) >= swipeConfig.threshold) {
      swiped.current = true
      onAction(actionFromSwipe(drag))
    }
    setDrag(0)
    start.current = null
  }

  const openDetails = () => {
    if (swiped.current) {
      swiped.current = false
      return
    }
    if (current) onDetails(current)
  }

  const showLastSearch = searchRun && searchRun.status !== 'running' && (searchRun.finished_at || searchRun.started_at)
  const noSuitableResults = !current && searchRun?.status === 'done' && searchRun.show_count === 0

  return <main className="screen cards-screen">
    <header className="screen-header">
      <div><span className="eyebrow">{copy.appName}</span><h1>{copy.cardsTitle}</h1></div>
      {canUndo && <button className="text-button" onClick={() => onAction('UNDO')}>↶ {copy.undo}</button>}
    </header>
    {copy.mock && <span className="mock-badge">{copy.mock}</span>}
    <button className="primary search-button" disabled={isRunning} onClick={() => { void onStartSearch() }}>{isRunning ? copy.searchInProgress : copy.findVacancies}</button>
    <SearchProgress run={searchRun} error={searchError} />
    {searchRun?.status === 'failed' && <button className="secondary search-retry" onClick={() => { void onStartSearch() }}>{copy.searchRetry}</button>}
    {showLastSearch && <div className="last-search" role="status"><span>{copy.lastSearch}: {new Date(showLastSearch).toLocaleString('ru-RU')}</span><strong>{copy.newSuitable}: {searchRun.show_count}</strong></div>}
    {current ? <>
      <div className="deck" onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); start.current = e.clientX }} onPointerMove={(e) => { if (start.current !== null) setDrag(e.clientX - start.current) }} onPointerUp={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId); end() }} onPointerCancel={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId); end() }}>
        <div className="swipe-hint left">{copy.dislike}</div><div className="swipe-hint right">{copy.interested}</div>
        <div className="card-drag" style={{ transform: `translateX(${drag}px) rotate(${drag / 18}deg)` }}><VacancyCard vacancy={current} onDetails={openDetails} /></div>
      </div>
      <div className="action-row"><button className="round-action dislike" onClick={() => onAction('DISLIKE')}>×</button><button className="primary apply-button" onClick={() => onAction('OPEN_APPLY_CONFIRMATION')}>{copy.apply}</button><button className={`round-action favorite ${favoriteIds.has(current.id) ? 'saved' : ''}`} aria-label={copy.favorite} onClick={() => onAction('TOGGLE_FAVORITE', current.id)}>♥</button></div>
    </> : noSuitableResults ? <div className="empty-state search-empty"><h2>{copy.noSuitable}</h2><div className="empty-actions"><button className="secondary" onClick={onNavigateProfile}>{copy.changeSources}</button><button className="secondary" onClick={onNavigateProfile}>{copy.changeSearchSettings}</button><button className="primary" onClick={() => { void onStartSearch() }}>{copy.searchRetry}</button></div></div> : <div className="empty-state"><h2>{copy.noCards}</h2><p>{copy.noCardsHint}</p>{searchRun?.status === 'failed' && <button className="primary" onClick={() => { void onStartSearch() }}>{copy.searchRetry}</button>}{!searchRun && <button className="primary" onClick={() => { void onStartSearch() }}>{copy.findVacancies}</button>}{canUndo && <button className="primary" onClick={() => onAction('UNDO')}>{copy.undo}</button>}</div>}
  </main>
}
