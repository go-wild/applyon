import type { ActionId } from '../domain/models'
export type ActionHandler = (payload?: unknown) => void | Promise<void>
export const createActionRegistry = (handlers: Partial<Record<ActionId, ActionHandler>>) => handlers
