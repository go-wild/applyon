import type { ActionId } from '../domain/models'
export type SwipeDirection = 'LEFT' | 'RIGHT'
export const swipeConfig = { threshold: 90, interestedDirection: 'RIGHT' as const, dislikeDirection: 'LEFT' as const }
export const directionFromDelta = (horizontalDelta: number): SwipeDirection => horizontalDelta < 0 ? 'LEFT' : 'RIGHT'
export const actionFromSwipe = (horizontalDelta: number): ActionId => directionFromDelta(horizontalDelta) === 'LEFT' ? 'DISLIKE' : 'OPEN_APPLY_CONFIRMATION'
