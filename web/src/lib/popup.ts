import { tg, type PopupButton } from '../tg'

// Лимиты Telegram: при превышении showPopup бросает исключение и попап не показывается.
const MAX_TITLE = 64
const MAX_MESSAGE = 256

function clip(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

/**
 * Попап с кнопками → Promise с id нажатой кнопки (v3.1).
 *
 * Telegram сообщает нажатую кнопку только через callback — второй аргумент
 * ``showPopup(params, callback)``; сам вызов ничего не возвращает. В v3
 * ожидался Promise, поэтому «Повторить» никогда не срабатывала.
 * Закрытие без кнопки (пустая строка), старый клиент (< 6.2) или уже
 * открытый попап (исключение) → ``null``.
 */
export function showPopupButtons(
  message: string,
  buttons: PopupButton[],
  title?: string,
): Promise<string | null> {
  return new Promise((resolve) => {
    const app = tg
    if (!app) {
      resolve(null)
      return
    }
    let settled = false
    const finish = (id: string | null | undefined) => {
      if (settled) return
      settled = true
      resolve(id ? id : null)
    }
    try {
      app.showPopup(
        {
          title: title ? clip(title, MAX_TITLE) : undefined,
          message: clip(message || ' ', MAX_MESSAGE),
          buttons,
        },
        (buttonId) => finish(buttonId),
      )
    } catch {
      finish(null)
    }
  })
}

/** Попап ошибки отправки с рабочей кнопкой «Повторить». */
export function showSendErrorPopup(message: string): Promise<string | null> {
  return showPopupButtons(
    message,
    [
      { id: 'retry', type: 'default', text: 'Повторить' },
      { id: 'cancel', type: 'destructive', text: 'Отмена' },
    ],
    'Не получилось',
  )
}

/** showConfirm в булев промис; вне Telegram — window.confirm. */
export function showConfirmBox(message: string): Promise<boolean> {
  return new Promise((resolve) => {
    const app = tg
    if (app?.showConfirm) {
      app.showConfirm(message, (ok) => resolve(ok))
      return
    }
    if (typeof window !== 'undefined' && typeof window.confirm === 'function') {
      resolve(window.confirm(message))
      return
    }
    resolve(true)
  })
}
