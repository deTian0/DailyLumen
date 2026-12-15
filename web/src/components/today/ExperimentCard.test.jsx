import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ExperimentCard } from './ExperimentCard'

vi.mock('../WriteFlow', () => ({
  WriteFlow: ({ title }) => <button type="button">{title}</button>,
}))

describe('ExperimentCard', () => {
  it('渲染提案与最小目标', () => {
    render(
      <ExperimentCard
        health={{ readonly: false }}
        toast={() => {}}
        data={{
          date: '2099-08-01',
          proposals: [{ title: '少刷手机', metric: 'phone_h', direction: 'down', rationale: '偏高' }],
          active: [],
          minimal: {
            triggered: true,
            reasons: ['睡眠 5h < 6h'],
            goals: [{ id: 'sleep_recover', title: '今晚早睡一点', why: 'x' }],
          },
          note: '实验需确认',
        }}
      />,
    )
    expect(screen.getByText('少刷手机')).toBeTruthy()
    expect(screen.getByText('今晚早睡一点')).toBeTruthy()
    expect(screen.getByText('采纳并激活')).toBeTruthy()
    expect(screen.getByText('采纳最小目标')).toBeTruthy()
  })

  it('全空时不渲染', () => {
    const { container } = render(
      <ExperimentCard data={{ proposals: [], active: [], minimal: { goals: [] } }} />,
    )
    expect(container.firstChild).toBeNull()
  })
})
