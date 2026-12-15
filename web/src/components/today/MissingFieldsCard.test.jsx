import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MissingFieldsCard } from './MissingFieldsCard'

describe('MissingFieldsCard', () => {
  it('列出今日缺失提示', () => {
    render(
      <MissingFieldsCard
        focusDay="2099-01-14"
        completeness={{
          end: '2099-01-14',
          cta: '#/reports?tab=ctx',
          metrics: [
            { field: 'sleep_h', label: '睡眠', missing_days: ['2099-01-14'], missing_count: 1 },
          ],
        }}
      />,
    )
    expect(screen.getByText(/今天还缺「睡眠」/)).toBeTruthy()
    expect(screen.getByText('去补录 →')).toBeTruthy()
  })

  it('全覆盖时不渲染', () => {
    const { container } = render(
      <MissingFieldsCard completeness={{ metrics: [{ field: 'sleep_h', missing_days: [] }] }} />,
    )
    expect(container.firstChild).toBeNull()
  })
})
