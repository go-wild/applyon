export type AiDecision = 'APPLY' | 'SKIP' | 'NEED_INFO'
export type UserDecision = 'INTERESTED' | 'DISLIKE' | null
export type ScreenId = 'cards' | 'applications' | 'favorites' | 'stats' | 'profile' | 'details'
export type ActionId = 'DISLIKE' | 'LIKE' | 'APPLY' | 'TOGGLE_FAVORITE' | 'UNDO' | 'OPEN_APPLY_CONFIRMATION' | 'CANCEL_APPLY' | 'OPEN_DETAILS' | 'BACK_TO_CARDS' | 'OPEN_ORIGINAL'
export type VacancyViewModel = { id: number; title: string; company: string; location: string; salary: string; description: string; score: number; aiDecision: AiDecision; originalUrl: string; reasons: string[]; userDecision: UserDecision; employmentType?: string; workFormat?: string; allowedGeography?: string; requiredLanguage?: string; publicationDate?: string; summary?: string; responsibilities: string[]; requirements: string[]; risks: string[]; skills: string[]; source?: string; relocationVisaSupport?: string }
