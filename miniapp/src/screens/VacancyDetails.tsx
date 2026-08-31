import { copy } from '../config/copy'
import { telegramAdapter } from '../telegram/adapter'
import type { VacancyViewModel } from '../domain/models'
import { cardBlocks, densityLimits } from '../config/card'
import { blockRegistry } from '../registries/blocks'
export function VacancyDetails({ vacancy, onBack, onInterested }: { vacancy: VacancyViewModel; onBack: () => void; onInterested: () => void }) { return <main className="screen details-screen"><button className="back-button" onClick={onBack}>← {copy.back}</button><div className="detail-card"><span className="score">{vacancy.score}{copy.matchSuffix}</span><span className="company">{vacancy.company}</span><h1>{vacancy.title}</h1><div className="detail-info">{cardBlocks.filter((block) => block.visible).map((block) => <div className={`block block-${block.id}`} key={block.id}>{blockRegistry[block.id](vacancy, 'detailed', true)}</div>)}</div><p>{vacancy.description}</p><div className="detail-actions"><button className="primary" onClick={onInterested}>{copy.apply}</button><button className="secondary" onClick={() => telegramAdapter.openLink(vacancy.originalUrl)}>{copy.original} ↗</button></div></div></main> }
