export type CardDensity = 'compact' | 'standard' | 'detailed'
export type CardBlockId = 'title' | 'company' | 'score' | 'employment' | 'format' | 'location' | 'salary' | 'language' | 'publication' | 'summary' | 'responsibilities' | 'requirements' | 'reasons' | 'risks' | 'skills' | 'source' | 'relocation'
export const cardDensity: CardDensity = 'standard'
export const densityRank: Record<CardDensity, number> = { compact: 0, standard: 1, detailed: 2 }
export const densityLimits: Record<CardDensity, { requirements: number; reasons: number; risks: number; skills: number; descriptionLines: number }> = { compact: { requirements: 2, reasons: 2, risks: 1, skills: 3, descriptionLines: 2 }, standard: { requirements: 3, reasons: 3, risks: 2, skills: 5, descriptionLines: 3 }, detailed: { requirements: 6, reasons: 6, risks: 4, skills: 10, descriptionLines: 8 } }
export type CardBlockConfig = { id: CardBlockId; visible: boolean; minDensity?: CardDensity }
export const cardBlocks: CardBlockConfig[] = [
  { id: 'title', visible: true }, { id: 'company', visible: true }, { id: 'score', visible: true }, { id: 'salary', visible: true }, { id: 'format', visible: true }, { id: 'location', visible: true }, { id: 'language', visible: true }, { id: 'employment', visible: true }, { id: 'publication', visible: true, minDensity: 'detailed' }, { id: 'summary', visible: true }, { id: 'responsibilities', visible: true, minDensity: 'detailed' }, { id: 'requirements', visible: true }, { id: 'reasons', visible: true }, { id: 'risks', visible: true }, { id: 'skills', visible: true, minDensity: 'detailed' }, { id: 'source', visible: true, minDensity: 'detailed' }, { id: 'relocation', visible: true, minDensity: 'detailed' }
]
