import { cardBlocks, cardDensity, densityRank } from '../config/card'
import { copy } from '../config/copy'
import type { VacancyViewModel } from '../domain/models'
import { blockRegistry } from '../registries/blocks'

export function VacancyCard({ vacancy, onDetails }: { vacancy: VacancyViewModel; onDetails: () => void }) {
  const visibleBlocks = cardBlocks.filter((block) => block.visible && (!block.minDensity || densityRank[cardDensity] >= densityRank[block.minDensity]))
  return <article className="vacancy-card" onClick={onDetails}>{visibleBlocks.map((block) => <div className={`block block-${block.id}`} key={block.id}>{blockRegistry[block.id](vacancy, cardDensity, false)}</div>)}<button className="expand-button" onClick={(event) => { event.stopPropagation(); onDetails() }}>{copy.details}</button><small>{copy.detailsHint}</small></article>
}
