import type { ActionId } from './models'
export type DomainCommand = { type: ActionId; payload?: unknown }
export const createDispatcher = (actions: Partial<Record<ActionId, (payload?: unknown) => void | Promise<void>>>) => (command: DomainCommand) => actions[command.type]?.(command.payload)
