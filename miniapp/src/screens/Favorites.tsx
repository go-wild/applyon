import { copy } from '../config/copy'
import type { ActionId, VacancyViewModel } from '../domain/models'
import { VacancyCard } from '../components/VacancyCard'

export function Favorites({ vacancies, onAction, onDetails }: { vacancies: VacancyViewModel[]; onAction: (type: ActionId, payload?: unknown) => void; onDetails: (vacancy: VacancyViewModel) => void }) {
  return <main className="screen simple-screen favorites-screen"><span className="eyebrow">{copy.appName}</span><h1>{copy.favorites}</h1>{vacancies.length ? <div className="favorite-list">{vacancies.map((vacancy) => <div className="favorite-item" key={vacancy.id}><VacancyCard vacancy={vacancy} onDetails={() => onDetails(vacancy)} /><div className="favorite-actions"><button className="secondary" onClick={() => onAction('TOGGLE_FAVORITE', vacancy.id)}>{copy.favoriteRemove}</button><button className="primary" onClick={() => onAction('OPEN_APPLY_CONFIRMATION', vacancy)}>{copy.apply}</button></div></div>)}</div> : <div className="empty-state"><h2>{copy.emptyFavorites}</h2></div>}</main>
}
