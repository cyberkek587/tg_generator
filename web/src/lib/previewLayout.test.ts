import { describe, expect, it } from 'vitest'
import { fitImageToCell, getPreviewPageCount, getPreviewPageLayout, PREVIEW_IMAGE_OUTLINE } from './previewLayout'

describe('PDF preview geometry', () => {
  it('calculates one, two and multiple preview pages like the PDF builder', () => {
    expect(getPreviewPageCount(0, 1)).toBe(1)
    expect(getPreviewPageCount(1, 1)).toBe(1)
    expect(getPreviewPageCount(2, 2)).toBe(1)
    expect(getPreviewPageCount(5, 2)).toBe(3)
    expect(getPreviewPageCount(5, 4)).toBe(2)
  })

  it('uses the same A4 page ratio and physical margins as the PDF', () => {
    const layout = getPreviewPageLayout(1, false)

    expect(layout.page.aspectRatio).toBe('210 / 297')
    expect(layout.content.left).toBe('9.523809523809524%')
    expect(layout.content.right).toBe('9.523809523809524%')
    expect(layout.content.top).toBe('6.7340067340067336%')
    expect(layout.content.bottom).toBe('6.7340067340067336%')
    expect(layout.grid.gap).toBe('2.857142857142857cqw')
  })

  it('reserves exactly the PDF footer space only when a footer is enabled', () => {
    const withoutFooter = getPreviewPageLayout(1, false)
    const withFooter = getPreviewPageLayout(1, true)

    expect(withoutFooter.content.bottom).toBe('6.7340067340067336%')
    expect(withFooter.content.bottom).toBe('10.1010101010101%')
  })

  it('uses PDF ordering and grid dimensions for one, two and four photos', () => {
    const one = getPreviewPageLayout(1, false).grid
    const two = getPreviewPageLayout(2, false).grid
    const four = getPreviewPageLayout(4, false).grid

    expect(one.gridTemplateColumns).toBe('repeat(1, minmax(0, 1fr))')
    expect(one.gridTemplateRows).toBe('repeat(1, minmax(0, 1fr))')
    expect(two.gridTemplateColumns).toBe('repeat(1, minmax(0, 1fr))')
    expect(two.gridTemplateRows).toBe('repeat(2, minmax(0, 1fr))')
    expect(four.gridTemplateColumns).toBe('repeat(2, minmax(0, 1fr))')
    expect(four.gridTemplateRows).toBe('repeat(2, minmax(0, 1fr))')
  })

  it('keeps a fixed two-row grid on a partially filled final page', () => {
    // ReportLab allocates all cells for the selected layout and draws only
    // the images present on the last page. Preview must preserve that geometry.
    const partialTwo = getPreviewPageLayout(2, false).grid
    const partialFour = getPreviewPageLayout(4, false).grid

    expect(partialTwo.gridTemplateRows).toBe('repeat(2, minmax(0, 1fr))')
    expect(partialFour.gridTemplateColumns).toBe('repeat(2, minmax(0, 1fr))')
    expect(partialFour.gridTemplateRows).toBe('repeat(2, minmax(0, 1fr))')
  })

  it('scales images to the full cell while preserving proportions and avoiding a cell border', () => {
    const image = getPreviewPageLayout(2, false).image

    expect(image.width).toBe('100%')
    expect(image.height).toBe('100%')
    expect(image.objectFit).toBe('contain')
    expect(image.border).toBe(0)
    expect(PREVIEW_IMAGE_OUTLINE).toBe('0.25pt solid #EEEEEE')
  })

  it('fits landscape, portrait and square images to the same centered dimensions as PDF', () => {
    expect(fitImageToCell(1600, 900, 500, 600)).toEqual({ width: 500, height: 281.25 })
    expect(fitImageToCell(900, 1600, 500, 600)).toEqual({ width: 337.5, height: 600 })
    expect(fitImageToCell(1200, 1200, 500, 600)).toEqual({ width: 500, height: 500 })
    expect(fitImageToCell(0, 900, 500, 600)).toBeNull()
  })

  it('keeps PDF title typography proportional to the A4 page width', () => {
    const title = getPreviewPageLayout(2, false).title

    expect(title.fontSize).toBe('2.6878306878306875cqw')
    expect(title.lineHeight).toBe('3.359788359788359cqw')
    expect(title.marginBottom).toBe('4.592592592592593cqw')
    expect(title.fontFamily).toBe('"DejaVu Sans", sans-serif')
  })
})
