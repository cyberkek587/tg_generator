import type { CSSProperties } from 'react'

/** Physical A4 layout constants shared with app/services/pdf.py. */
const PAGE_WIDTH_MM = 210
const PAGE_HEIGHT_MM = 297
const PAGE_MARGIN_MM = 20
const GRID_GAP_MM = 6
const FOOTER_RESERVE_MM = 10
const TITLE_SIZE_PT = 16
const TITLE_LEADING_PT = 20
const TITLE_GAP_MM = 4
const FOOTER_FONT_PT = 9
const POINTS_PER_MM = 72 / 25.4
// ReportLab strokes 0.5pt centered on the image edge, then paints the image
// over the inner half. Only the outer 0.25pt remains visible in the PDF.
export const PREVIEW_IMAGE_OUTLINE = '0.25pt solid #EEEEEE'

const widthUnit = (value: number) => `${(value / PAGE_WIDTH_MM) * 100}cqw`
const widthPercent = (value: number) => `${(value / PAGE_WIDTH_MM) * 100}%`
const heightPercent = (value: number) => `${(value / PAGE_HEIGHT_MM) * 100}%`

export type PreviewPageLayout = {
  page: CSSProperties
  content: CSSProperties
  title: CSSProperties
  grid: CSSProperties
  image: CSSProperties
  footer: CSSProperties
}

export function getPreviewPageCount(photoCount: number, perPage: 1 | 2 | 4): number {
  return Math.max(1, Math.ceil(photoCount / perPage))
}

/** Same contain-and-center calculation as ReportLab's _draw_image(). */
export function fitImageToCell(
  imageWidth: number,
  imageHeight: number,
  cellWidth: number,
  cellHeight: number,
): { width: number; height: number } | null {
  if (imageWidth <= 0 || imageHeight <= 0 || cellWidth <= 0 || cellHeight <= 0) return null
  const scale = Math.min(cellWidth / imageWidth, cellHeight / imageHeight)
  return { width: imageWidth * scale, height: imageHeight * scale }
}

/**
 * Mirrors PDF geometry: 20 mm page margins, 6 mm cell gaps, a 10 mm footer
 * reserve, and 16/20 pt title typography on the first page.
 */
export function getPreviewPageLayout(perPage: 1 | 2 | 4, showFooter: boolean): PreviewPageLayout {
  const columns = perPage === 4 ? 2 : 1
  const rows = perPage === 1 ? 1 : 2

  return {
    page: {
      aspectRatio: `${PAGE_WIDTH_MM} / ${PAGE_HEIGHT_MM}`,
      containerType: 'inline-size',
    },
    content: {
      position: 'absolute',
      left: widthPercent(PAGE_MARGIN_MM),
      right: widthPercent(PAGE_MARGIN_MM),
      top: heightPercent(PAGE_MARGIN_MM),
      bottom: heightPercent(PAGE_MARGIN_MM + (showFooter ? FOOTER_RESERVE_MM : 0)),
      display: 'flex',
      flexDirection: 'column',
      minHeight: 0,
    },
    title: {
      flex: 'none',
      // PDF's first title baseline is 16 pt below the top margin; its image
      // area then starts 20 pt after the last baseline plus the 4 mm gap.
      marginBottom: widthUnit(TITLE_SIZE_PT / POINTS_PER_MM + TITLE_GAP_MM),
      fontSize: widthUnit(TITLE_SIZE_PT / POINTS_PER_MM),
      lineHeight: widthUnit(TITLE_LEADING_PT / POINTS_PER_MM),
      fontWeight: 700,
      fontFamily: '"DejaVu Sans", sans-serif',
      textAlign: 'center',
      overflowWrap: 'anywhere',
    },
    grid: {
      display: 'grid',
      flex: '1 1 0%',
      minHeight: 0,
      gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
      gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))`,
      gap: widthUnit(GRID_GAP_MM),
    },
    image: {
      display: 'block',
      // ReportLab scales every source image up or down to the largest size
      // that fits its cell. `auto` dimensions only capped browser thumbnails
      // at their 300px source size, making the preview much smaller than PDF.
      width: '100%',
      height: '100%',
      objectFit: 'contain',
      border: 0,
    },
    footer: {
      position: 'absolute',
      // CSS positions the line box bottom; PDF positions the text baseline
      // 2 pt above the 10 mm footer coordinate.
      bottom: heightPercent(PAGE_MARGIN_MM / 2),
      color: '#888888',
      fontSize: widthUnit(FOOTER_FONT_PT / POINTS_PER_MM),
      lineHeight: 1,
    },
  }
}
