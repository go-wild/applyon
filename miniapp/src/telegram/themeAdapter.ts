import { telegramAdapter } from './adapter'
export const applyTelegramTheme = () => { const theme = telegramAdapter.getTheme(); for (const [key, value] of Object.entries({ background: theme.background, surface: theme.surface, ink: theme.text, muted: theme.muted, accent: theme.accent })) document.documentElement.style.setProperty(`--${key}`, value) }
