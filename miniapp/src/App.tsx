import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { vacancyApi } from './api/vacancies'
import { BottomNav } from './components/BottomNav'
import { ConfirmDialog } from './components/ConfirmDialog'
import { confirmationFlows } from './config/confirmation'
import { copy } from './config/copy'
import { createDispatcher } from './domain/dispatcher'
import type { ActionId, ScreenId, VacancyViewModel } from './domain/models'
import type { ProfileDto, SourceCheckDto, SourceSettingsDto } from './api/dto'
import { mapVacancy } from './mappers/vacancyMapper'
import { createActionRegistry } from './registries/actions'
import { Cards } from './screens/Cards'
import { Favorites } from './screens/Favorites'
import { Applications, Profile, Stats } from './screens/OtherScreens'
import { VacancyDetails } from './screens/VacancyDetails'
import { applyTelegramTheme } from './telegram/themeAdapter'
import { useSearchProgress } from './hooks/useSearchProgress'
import './styles.css'
import './snackbar.css'
import './favorites.css'
import './card-info.css'
import './mobile-card.css'
import './cards-layout.css'
import './search-progress.css'
import './source-settings.css'

export default function App() {
  const [vacancies, setVacancies] = useState<VacancyViewModel[]>([]); const [favoriteVacancies, setFavoriteVacancies] = useState<VacancyViewModel[]>([]); const [history, setHistory] = useState<VacancyViewModel[]>([]); const [applied, setApplied] = useState<VacancyViewModel[]>([]); const [sourceSettings, setSourceSettings] = useState<SourceSettingsDto | null>(null); const [profile, setProfile] = useState<ProfileDto | null>(null); const [favoriteIds, setFavoriteIds] = useState<Set<number>>(new Set()); const [loading, setLoading] = useState(true); const [error, setError] = useState<string | null>(null); const [screen, setScreen] = useState<ScreenId>('cards'); const [details, setDetails] = useState<VacancyViewModel | null>(null); const [confirmation, setConfirmation] = useState<VacancyViewModel | null>(null); const [notice, setNotice] = useState<string | null>(null)
  const hiddenIdsRef = useRef(new Set<number>())
  const dispatchRef = useRef<(command: { type: ActionId; payload?: unknown }) => void | Promise<void>>(() => undefined)
  const loadData = useCallback(async () => { setLoading(true); setError(null); try { const [cards, favorites, applications, sources, profileDto] = await Promise.all([vacancyApi.listMatches(), vacancyApi.listFavorites(), vacancyApi.listApplications(), vacancyApi.getSourceSettings(), vacancyApi.getProfile()]); const mappedCards = cards.map(mapVacancy); const mappedFavorites = favorites.map(mapVacancy); setVacancies(mappedCards.filter((item) => !hiddenIdsRef.current.has(item.id))); setFavoriteVacancies(mappedFavorites); setFavoriteIds(new Set(mappedFavorites.map((item) => item.id))); setApplied(applications.map(mapVacancy)); setSourceSettings(sources); setProfile(profileDto) } catch { setError(copy.loadError) } finally { setLoading(false) } }, [])
  useEffect(() => { loadData(); applyTelegramTheme() }, [loadData])
  useEffect(() => { if (!notice) return; const timer = window.setTimeout(() => setNotice(null), 2200); return () => window.clearTimeout(timer) }, [notice])
  const current = vacancies[0]
  const refreshRealtimeCards = useCallback(async () => {
    try {
      const mapped = (await vacancyApi.listMatches()).map(mapVacancy)
      setVacancies((items) => {
        const existing = new Set(items.map((item) => item.id))
        const incoming = mapped.filter((item) => !existing.has(item.id) && !hiddenIdsRef.current.has(item.id))
        return [...items, ...incoming]
      })
    } catch { /* Progress polling should not replace the deck with a global error. */ }
  }, [])
  const { run: searchRun, error: searchError, starting, startSearch } = useSearchProgress(refreshRealtimeCards)
  const completedRunRef = useRef<number | null>(null)
  useEffect(() => {
    if (searchRun?.status === 'done' && completedRunRef.current !== searchRun.run_id) {
      completedRunRef.current = searchRun.run_id
      void loadData()
    }
  }, [loadData, searchRun?.run_id, searchRun?.status])
  const updateSources = async (settings: SourceSettingsDto) => { try { setSourceSettings(await vacancyApi.updateSourceSettings(settings)) } catch { setError(copy.loadError) } }
  const addSource = async (url: string) => { try { await vacancyApi.addCustomSource(url); setSourceSettings(await vacancyApi.getSourceSettings()) } catch { setError(copy.loadError) } }
  const checkSource = async (id: number): Promise<SourceCheckDto> => { const result = await vacancyApi.checkCustomSource(id); setSourceSettings(await vacancyApi.getSourceSettings()); return result }
  const deleteSource = async (id: number) => { try { await vacancyApi.deleteCustomSource(id); setSourceSettings(await vacancyApi.getSourceSettings()) } catch { setError(copy.loadError) } }
  const toggleSource = async (id: number, enabled: boolean) => { try { await vacancyApi.toggleCustomSource(id, enabled); setSourceSettings(await vacancyApi.getSourceSettings()) } catch { setError(copy.loadError) } }
  const removeCurrent = useCallback((decision: 'INTERESTED' | 'DISLIKE') => { if (!current) return; hiddenIdsRef.current.add(current.id); setHistory((items) => [...items, { ...current, userDecision: decision }]); setVacancies((items) => items.slice(1)); if (decision === 'DISLIKE') setNotice(copy.dislikeNotice) }, [current])
  const actionRegistry = useMemo(() => createActionRegistry({
    DISLIKE: () => { if (current) { vacancyApi.decide(current.id, 'DISLIKE').then(() => removeCurrent('DISLIKE')).catch(() => setError(copy.loadError)) } }, OPEN_APPLY_CONFIRMATION: (payload) => { const target = payload as VacancyViewModel | undefined; setConfirmation(target ?? current ?? null) }, LIKE: () => confirmation ? vacancyApi.decide(confirmation.id, 'LIKE') : Promise.resolve(),
    TOGGLE_FAVORITE: (payload) => { const vacancyId = Number(payload); if (!Number.isFinite(vacancyId)) return; vacancyApi.toggleFavorite(vacancyId).then((isFavorite) => { setFavoriteIds((ids) => { const next = new Set(ids); if (isFavorite) next.add(vacancyId); else next.delete(vacancyId); return next }); setFavoriteVacancies((items) => isFavorite ? [...items, vacancies.find((item) => item.id === vacancyId)].filter(Boolean) as VacancyViewModel[] : items.filter((item) => item.id !== vacancyId)); setNotice(isFavorite ? copy.favoriteSaved : copy.favoriteRemove) }).catch(() => setError(copy.loadError)) },
    APPLY: () => { if (!confirmation) return; vacancyApi.apply(confirmation.id).then(() => { hiddenIdsRef.current.add(confirmation.id); setApplied((items) => [...items, { ...confirmation, userDecision: 'INTERESTED' }]); setHistory((items) => [...items, { ...confirmation, userDecision: 'INTERESTED' }]); setVacancies((items) => items.filter((item) => item.id !== confirmation.id)); setConfirmation(null) }).catch(() => setError(copy.loadError)) },
    CANCEL_APPLY: () => setConfirmation(null), UNDO: () => { const previous = history.at(-1); if (previous) { vacancyApi.undo(previous.id).then(() => { hiddenIdsRef.current.delete(previous.id); setVacancies((items) => [{ ...previous, userDecision: null }, ...items]); setHistory((items) => items.slice(0, -1)); setNotice(copy.undoNotice) }).catch(() => setError(copy.loadError)) } },
    OPEN_DETAILS: (payload) => { setDetails(payload as VacancyViewModel); setScreen('details') }, BACK_TO_CARDS: () => { setDetails(null); setScreen('cards') }, OPEN_ORIGINAL: () => undefined
  }), [confirmation, current, history, removeCurrent])
  const dispatch = useMemo(() => createDispatcher(actionRegistry), [actionRegistry]); dispatchRef.current = dispatch
  const confirmApply = async () => { await dispatchRef.current({ type: confirmationFlows.apply.explicitAction.toUpperCase() as ActionId }); dispatchRef.current({ type: 'APPLY' }) }
  const content = loading ? <main className="screen simple-screen"><p>{copy.loading}</p></main> : error ? <main className="screen simple-screen"><p>{error}</p><button className="primary" onClick={loadData}>{copy.retry}</button></main> : screen === 'cards' ? <Cards vacancies={vacancies} favoriteIds={favoriteIds} canUndo={history.length > 0} searchRun={searchRun} searchError={searchError} starting={starting} onStartSearch={startSearch} onNavigateProfile={() => setScreen('profile')} onAction={(type, payload) => dispatch({ type, payload })} onDetails={(v) => dispatch({ type: 'OPEN_DETAILS', payload: v })} /> : screen === 'applications' ? <Applications applied={applied} /> : screen === 'favorites' ? <Favorites vacancies={favoriteVacancies} onAction={(type, payload) => dispatch({ type, payload })} onDetails={(v) => dispatch({ type: 'OPEN_DETAILS', payload: v })} /> : screen === 'stats' ? <Stats count={applied.length} /> : screen === 'profile' ? <Profile settings={sourceSettings} strategy={profile?.search_strategy ?? null} onUpdate={updateSources} onAdd={addSource} onCheck={checkSource} onDelete={deleteSource} onToggle={toggleSource} /> : details ? <VacancyDetails vacancy={details} onBack={() => dispatch({ type: 'BACK_TO_CARDS' })} onInterested={() => dispatch({ type: 'OPEN_APPLY_CONFIRMATION', payload: details })} /> : null
  return <div className="app-shell"><div className="content">{content}</div>{screen !== 'details' && <BottomNav current={screen} onNavigate={setScreen} />}{notice && <div className="snackbar" role="status">{notice}</div>}{confirmation && <ConfirmDialog onCancel={() => dispatch({ type: 'CANCEL_APPLY' })} onConfirm={confirmApply} />}</div>
}
