import { describe, expect, it } from 'vitest'
import { loadPersistedSettings } from './settings'

describe('settings (FIX-12): CloudStorage читается и приоритетнее localStorage', () => {
  it('облако побеждает localStorage', async () => {
    const result = await loadPersistedSettings({
      cloudGet: async () => '{"color":true,"perPage":4}',
      localGet: () => '{"color":false,"perPage":1}',
    })
    expect(result).toEqual({ color: true, perPage: 4 })
  })

  it('без облака читается localStorage', async () => {
    const result = await loadPersistedSettings({
      cloudGet: async () => null,
      localGet: () => '{"color":true}',
    })
    expect(result).toEqual({ color: true })
  })

  it('битый JSON в облаке — фолбэк на localStorage', async () => {
    const result = await loadPersistedSettings({
      cloudGet: async () => '{broken json',
      localGet: () => '{"perPage":2}',
    })
    expect(result).toEqual({ perPage: 2 })
  })

  it('пусто везде → null', async () => {
    const result = await loadPersistedSettings({
      cloudGet: async () => null,
      localGet: () => null,
    })
    expect(result).toBeNull()
  })

  it('ошибка чтения облака не падает — читается localStorage', async () => {
    const result = await loadPersistedSettings({
      cloudGet: async () => {
        throw new Error('cloud unavailable')
      },
      localGet: () => '{"pageNumbers":false}',
    })
    expect(result).toEqual({ pageNumbers: false })
  })
})
