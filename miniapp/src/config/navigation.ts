import type { ScreenId } from '../domain/models'
export const navigation: { id: Exclude<ScreenId, 'details'>; labelKey: 'cards' | 'applications' | 'favorites' | 'stats' | 'profile' }[] = [{ id: 'cards', labelKey: 'cards' }, { id: 'applications', labelKey: 'applications' }, { id: 'favorites', labelKey: 'favorites' }, { id: 'stats', labelKey: 'stats' }, { id: 'profile', labelKey: 'profile' }]
