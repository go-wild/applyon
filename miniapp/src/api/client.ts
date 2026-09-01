import { getTelegramInitData } from '../telegram/webApp'

export class ApiError extends Error { constructor(public readonly status: number) { super(`API ${status}`) } }
export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> { const headers = new Headers(options.headers); const initData = getTelegramInitData(); if (initData) headers.set('X-Telegram-Init-Data', initData); const devCandidate = import.meta.env.VITE_DEV_CANDIDATE_ID || import.meta.env.VITE_MINIAPP_DEV_CANDIDATE_ID; if (import.meta.env.DEV && !initData && devCandidate) headers.set('X-Dev-Candidate-Id', devCandidate); const response = await fetch(path, { ...options, headers }); if (!response.ok) throw new ApiError(response.status); return response.json() as Promise<T> }
