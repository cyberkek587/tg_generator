import { beforeEach, describe, expect, it, vi } from 'vitest'

const showPopupMock = vi.fn()
const showConfirmMock = vi.fn()

vi.mock('../tg', () => ({
  tg: {
    showPopup: (...args: unknown[]) => showPopupMock(...args),
    showConfirm: (...args: unknown[]) => showConfirmMock(...args),
  },
  getTg: () => null,
  currentUserId: () => 1,
}))

import { showSendErrorPopup, showConfirmBox } from './popup'

type PopupParams = { title?: string; message: string; buttons: { id: string; text: string }[] }
type PopupCallback = (buttonId: string) => void

/** Как настоящий клиент: вызов возвращает undefined, кнопка приходит в callback. */
function pressButton(id: string) {
  showPopupMock.mockImplementation((_params: PopupParams, cb: PopupCallback) => {
    setTimeout(() => cb(id), 0)
    return undefined
  })
}

describe('popup: id кнопки приходит через callback, как в Telegram', () => {
  beforeEach(() => {
    showPopupMock.mockReset()
    showConfirmMock.mockReset()
  })

  it('«Повторить» → retry', async () => {
    pressButton('retry')
    await expect(showSendErrorPopup('Не удалось отправить отчёт')).resolves.toBe('retry')
  })

  it('callback передаётся вторым аргументом', async () => {
    pressButton('cancel')
    await showSendErrorPopup('ошибка')
    expect(typeof showPopupMock.mock.calls[0][1]).toBe('function')
  })

  it('попап собран правильно: retry + cancel, заголовок «Не получилось»', async () => {
    pressButton('')
    await showSendErrorPopup('сеть пропала')
    const params = showPopupMock.mock.calls[0][0] as PopupParams
    expect(params.title).toBe('Не получилось')
    expect(params.buttons.map((button) => button.id)).toEqual(['retry', 'cancel'])
    expect(params.buttons[0].text).toBe('Повторить')
  })

  it('«Отмена» → cancel', async () => {
    pressButton('cancel')
    await expect(showSendErrorPopup('ошибка')).resolves.toBe('cancel')
  })

  it('закрыли без кнопки (пустая строка) → null', async () => {
    pressButton('')
    await expect(showSendErrorPopup('ошибка')).resolves.toBeNull()
  })

  it('клиент бросил исключение (старая версия / попап уже открыт) → null', async () => {
    showPopupMock.mockImplementation(() => {
      throw new Error('WebAppPopupOpened')
    })
    await expect(showSendErrorPopup('ошибка')).resolves.toBeNull()
  })

  it('длинное сообщение обрезается до лимита Telegram (256)', async () => {
    pressButton('')
    await showSendErrorPopup('x'.repeat(500))
    const params = showPopupMock.mock.calls[0][0] as PopupParams
    expect(params.message.length).toBe(256)
  })

  it('showConfirmBox резолвится выбранным ответом', async () => {
    showConfirmMock.mockImplementation((_message: unknown, cb: (ok: boolean) => void) => cb(true))
    await expect(showConfirmBox('Отправить без них?')).resolves.toBe(true)
  })
})
