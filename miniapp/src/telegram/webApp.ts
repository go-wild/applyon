type TelegramWebApp = {
  initData?: string
  ready?: () => void
  expand?: () => void
}

type TelegramWindow = Window & {
  Telegram?: { WebApp?: TelegramWebApp }
}

export function getTelegramWebApp(): TelegramWebApp | undefined {
  return (window as TelegramWindow).Telegram?.WebApp
}

export function initializeTelegramWebApp(): void {
  const webApp = getTelegramWebApp()
  if (!webApp) {
    console.warn('[ApplyOn] Telegram WebApp SDK is unavailable')
    return
  }

  webApp.ready?.()
  webApp.expand?.()

  const initData = webApp.initData ?? ''
  console.info(`[ApplyOn] Telegram initData present=${Boolean(initData)} length=${initData.length}`)
}

export function getTelegramInitData(): string {
  return getTelegramWebApp()?.initData ?? ''
}
