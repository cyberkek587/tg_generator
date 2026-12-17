import { describe, expect, it } from 'vitest'
import { FULL_RECT, editFromCrop, normalizeRotation, rotateRect } from './compress'

describe('кадр и поворот (v3.3)', () => {
  it('поворот по часовой и обратно возвращает тот же кадр', () => {
    const rect = { x: 0.1, y: 0.2, w: 0.3, h: 0.4 }
    const back = rotateRect(rotateRect(rect, true), false)
    expect(back.x).toBeCloseTo(rect.x)
    expect(back.y).toBeCloseTo(rect.y)
    expect(back.w).toBeCloseTo(rect.w)
    expect(back.h).toBeCloseTo(rect.h)
  })

  it('четыре поворота по часовой — исходный кадр', () => {
    let rect = { x: 0.05, y: 0.1, w: 0.5, h: 0.25 }
    const start = { ...rect }
    for (let i = 0; i < 4; i += 1) rect = rotateRect(rect, true)
    expect(rect.x).toBeCloseTo(start.x)
    expect(rect.h).toBeCloseTo(start.h)
  })

  it('левый верхний угол после поворота по часовой уходит в правый верхний', () => {
    expect(rotateRect({ x: 0, y: 0, w: 0.5, h: 0.5 }, true)).toEqual({ x: 0.5, y: 0, w: 0.5, h: 0.5 })
  })

  it('старый пиксельный crop → весь кадр без поворота', () => {
    expect(editFromCrop({ x: 120, y: 40, w: 900, h: 600, rotation: 90 })).toEqual({ rect: FULL_RECT, rotation: 0 })
  })

  it('нормальный crop читается как есть, поворот нормализуется', () => {
    expect(editFromCrop({ x: 0, y: 0.1, w: 1, h: 0.5, rotation: -90 })).toEqual({
      rect: { x: 0, y: 0.1, w: 1, h: 0.5 },
      rotation: 270,
    })
    expect(normalizeRotation(450)).toBe(90)
  })
})
