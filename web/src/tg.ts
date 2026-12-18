/** Типизированная обёртка над window.Telegram.WebApp. */
export type TgTheme = {
  bg_color: string
  text_color: string
  hint_color: string
  link_color: string
  button_color: string
  button_text_color: string
  secondary_bg_color: string
  header_bg_color: string
  section_bg_color: string
  section_header_text_color: string
  subtitle_text_color: string
  destructive_text_color: string
}

export type TgUser = {
  id: number
  first_name?: string
  last_name?: string
  username?: string
}

export type PopupButton = { id: string; type?: 'default' | 'ok' | 'close' | 'destructive'; text: string }

export type TgWebApp = {
  ready: () => void
  expand: () => void
  close: () => void
  version: string
  platform: string
  initDataUnsafe: { user?: TgUser }
  initData: string
  themeParams: Partial<TgTheme>
  colorScheme: 'light' | 'dark'
  MainButton: {
    text: string
    color: string
    textColor: string
    isVisible: boolean
    isProgressVisible: boolean
    isActive: boolean
    setText: (text: string) => void
    onClick: (cb: () => void) => void
    offClick: (cb: () => void) => void
    show: () => void
    hide: () => void
    enable: () => void
    disable: () => void
    showProgress: (leaveActive?: boolean) => void
    hideProgress: () => void
    setParams: (params: { text_color?: string; color?: string; is_active?: boolean }) => void
  }
  BackButton: {
    isVisible: boolean
    onClick: (cb: () => void) => void
    offClick: (cb: () => void) => void
    show: () => void
    hide: () => void
  }
  SecondaryButton?: {
    text: string
    isVisible: boolean
    onClick: (cb: () => void) => void
    offClick: (cb: () => void) => void
    show: () => void
    hide: () => void
    setText: (text: string) => void
  }
  HapticFeedback: {
    impactOccurred: (style: 'light' | 'medium' | 'heavy' | 'rigid' | 'soft') => void
    notificationOccurred: (type: 'error' | 'success' | 'warning') => void
    selectionChanged: () => void
  }
  CloudStorage: {
    getItem: (key: string, cb: (err: unknown, value?: string) => void) => void
    setItem: (key: string, value: string, cb?: (err: unknown, ok?: boolean) => void) => void
  }
  onEvent: (name: string, cb: () => void) => void
  offEvent: (name: string, cb: () => void) => void
  disableVerticalSwipes?: () => void
  enableVerticalSwipes?: () => void
  enableClosingConfirmation: () => void
  disableClosingConfirmation: () => void
  /** id нажатой кнопки приходит ТОЛЬКО в callback (пустая строка — закрыли без кнопки). */
  showPopup: (
    params: {
      title?: string
      message: string
      buttons?: PopupButton[]
    },
    callback?: (buttonId: string) => void,
  ) => void
  showConfirm: (message: string, cb: (ok: boolean) => void) => void
  setHeaderColor?: (color: string) => void
  setBackgroundColor?: (color: string) => void
  isVerticalSwipesEnabled?: boolean
}

export function getTg(): TgWebApp | null {
  if (typeof window === 'undefined') return null
  return window.Telegram?.WebApp ?? null
}

export const tg = getTg()

export function currentUserId(): number | null {
  return tg?.initDataUnsafe?.user?.id ?? null
}

export function safeAreaStyle(): Record<string, string> {
  return {
    paddingTop: 'var(--tg-safe-area-inset-top, 0px)',
    paddingBottom: 'calc(var(--tg-safe-area-inset-bottom, 0px) + var(--tg-content-safe-area-inset-bottom, 0px))',
  }
}
