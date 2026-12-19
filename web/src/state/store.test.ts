import { describe, expect, it } from 'vitest'
import { initialState, reducer } from './store'

describe('preview title editing', () => {
  it('updates the title in shared state without resetting photos or settings', () => {
    const state = {
      ...initialState,
      title: 'Старый заголовок',
      settings: { ...initialState.settings, perPage: 2 as const, dateInFooter: true },
    }

    const next = reducer(state, { type: 'title', title: 'Новый заголовок' })

    expect(next.title).toBe('Новый заголовок')
    expect(next.photos).toBe(state.photos)
    expect(next.settings).toBe(state.settings)
  })

  it('keeps the edited title when the page layout is changed', () => {
    const typed = reducer(initialState, { type: 'title', title: 'Первый вариант' })
    const edited = reducer(typed, { type: 'title', title: 'Заголовок из предпросмотра' })

    const next = reducer(edited, { type: 'settings', patch: { perPage: 2 } })

    expect(next.title).toBe('Заголовок из предпросмотра')
    expect(next.settings.perPage).toBe(2)
  })

  it('keeps the server timezone after resetting the report', () => {
    const state = { ...initialState, timezone: 'UTC' }

    expect(reducer(state, { type: 'reset' }).timezone).toBe('UTC')
  })
})
