import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SourceBadge, sourceMeta } from './SourceBadge'

describe('SourceBadge', () => {
  it('显示截图/导出/手填文字徽标', () => {
    const { rerender } = render(<SourceBadge kind="screenshot" />)
    expect(screen.getByText('截图')).toBeTruthy()
    rerender(<SourceBadge kind="export_file" />)
    expect(screen.getByText('导出')).toBeTruthy()
    rerender(<SourceBadge kind="manual" />)
    expect(screen.getByText('手填')).toBeTruthy()
  })

  it('sourceMeta 含 title', () => {
    expect(sourceMeta('manual').title).toMatch(/手填/)
  })
})
