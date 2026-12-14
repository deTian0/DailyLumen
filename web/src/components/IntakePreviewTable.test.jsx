import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { IntakePreviewTable } from './IntakePreviewTable'

describe('IntakePreviewTable', () => {
  it('展示校验徽标文字与字段', () => {
    render(
      <IntakePreviewTable
        preview={{
          level: 'warn',
          fields: { 饮食热量_kcal: 1800 },
          findings: [{ field: '饮食热量_kcal', level: 'warn', code: 'suspicious', message: '偏高' }],
          conflicts: [],
        }}
      />,
    )
    expect(screen.getAllByText('需确认').length).toBeGreaterThan(0)
    expect(screen.getAllByText('饮食热量_kcal').length).toBeGreaterThan(0)
    expect(screen.getByText('1800')).toBeTruthy()
    expect(screen.getByText(/偏高/)).toBeTruthy()
  })

  it('reject 时提示不可确认', () => {
    render(
      <IntakePreviewTable
        preview={{
          level: 'reject',
          can_confirm: false,
          fields: {},
          findings: [{ field: 'bedtime', level: 'reject', code: 'required_missing', message: '缺少必填字段 bedtime' }],
        }}
      />,
    )
    expect(screen.getAllByText('拒绝入库').length).toBeGreaterThan(0)
    expect(screen.getByRole('alert').textContent).toMatch(/不可确认/)
  })

  it('冲突面板默认保留手填说明', () => {
    render(
      <IntakePreviewTable
        preview={{
          level: 'ok',
          fields: { 睡眠时长_h: 8 },
          conflicts: [{ field: 'sleep_h', existing: 6.5, incoming: 8, default: 'keep_existing' }],
        }}
      />,
    )
    expect(screen.getAllByText(/保留手填/).length).toBeGreaterThan(0)
  })

  it('可编辑时触发 onChange', () => {
    const onChange = vi.fn()
    render(
      <IntakePreviewTable
        editable
        preview={{ level: 'ok', fields: { 饮食热量_kcal: 1000 } }}
        onChange={onChange}
      />,
    )
    const input = screen.getByRole('textbox', { name: '编辑 饮食热量_kcal' })
    fireEvent.change(input, { target: { value: '1200' } })
    expect(onChange).toHaveBeenCalled()
    expect(onChange.mock.calls.at(-1)[0]['饮食热量_kcal']).toBe('1200')
  })

  it('partial 强提示', () => {
    render(
      <IntakePreviewTable
        preview={{
          level: 'warn',
          records: [{
            field: 'phone_h', value: 3, source_kind: 'screenshot', is_partial: true,
          }],
        }}
      />,
    )
    expect(screen.getByRole('status').textContent).toMatch(/partial/)
  })
})
