import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PathCard } from './PathCard'

vi.mock('../lib/api', () => ({
  api: {
    life: vi.fn(),
    pathToggle: vi.fn(),
  },
}))

import { api } from '../lib/api'

const samplePaths = [
  {
    key: 'demo',
    label: '演示路径',
    status: 'active',
    progress: { units_done: 1, units_total: 3, pct: 33.3, core_pct: 50 },
    pace: { label: '正常', expected_h: 4, actual_h: 4 },
    next: { module_id: 'M01', id: 'U02', name: '单元乙', redo: true },
    week_actual_h: 1.5,
    weekly_hours: 4,
  },
  {
    key: 'paused-one',
    label: '暂停路径',
    status: 'paused',
    progress: { units_done: 0, units_total: 2, pct: 0, core_pct: 0 },
    pace: { label: '暂停中' },
    next: null,
    week_actual_h: 0,
    weekly_hours: 2,
  },
  {
    key: 'done-one',
    label: '完成路径',
    status: 'done',
    progress: { units_done: 2, units_total: 2, pct: 100, core_pct: 100 },
    pace: { label: '已完成' },
    next: null,
    week_actual_h: 0,
    weekly_hours: 2,
  },
]

const detailModules = [
  {
    id: 'M01',
    name: '基础',
    elective: false,
    prereqs: [],
    units_done: 1,
    units_total: 2,
    units: [
      { id: 'U01', name: '甲', done: true, redo: false, hours: 1 },
      { id: 'U02', name: '乙', done: false, redo: true, hours: 1 },
    ],
  },
]

describe('PathCard', () => {
  beforeEach(() => {
    api.life.mockReset()
    api.pathToggle.mockReset()
    api.life.mockResolvedValue({ data: { count: 0, cards: [] }, text: '' })
  })

  it('renders empty hint', () => {
    render(<PathCard paths={[]} />)
    expect(screen.getByText(/暂无学习路径/)).toBeTruthy()
  })

  it('shows progress pace and next unit neutrally', () => {
    render(<PathCard paths={samplePaths} date="2026-12-16" />)
    expect(screen.getByText('演示路径')).toBeTruthy()
    expect(screen.getByText('正常')).toBeTruthy()
    expect(screen.getByText(/下一课 M01-U02 单元乙 ⟲/)).toBeTruthy()
    expect(screen.queryByText(/落后|警告/)).toBeNull()
  })

  it('filters by status chips', () => {
    render(<PathCard paths={samplePaths} date="2026-12-16" />)
    expect(screen.getByText('演示路径')).toBeTruthy()
    expect(screen.getByText('暂停路径')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '进行中' }))
    expect(screen.getByText('演示路径')).toBeTruthy()
    expect(screen.queryByText('暂停路径')).toBeNull()
    expect(screen.queryByText('完成路径')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '暂停' }))
    expect(screen.getByText('暂停路径')).toBeTruthy()
    expect(screen.queryByText('演示路径')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '已完成' }))
    expect(screen.getByText('完成路径')).toBeTruthy()
  })

  it('shows due badge when cards due', async () => {
    api.life.mockImplementation((path) => {
      if (String(path).includes('/cards/due')) {
        return Promise.resolve({ data: { count: 3, cards: [{}, {}, {}] }, text: '' })
      }
      return Promise.resolve({ data: { count: 0, cards: [] }, text: '' })
    })
    render(<PathCard paths={[samplePaths[0]]} date="2026-12-16" />)
    expect(await screen.findByText('到期 3')).toBeTruthy()
  })

  it('opens readonly docs drawer', async () => {
    api.life.mockImplementation((path) => {
      if (String(path).endsWith('/docs')) {
        return Promise.resolve({
          data: {
            key: 'demo',
            knowledge_map: { present: true, truncated: false, text: '地图摘要' },
            materials: { present: true, truncated: false, text: '选材一行' },
            weekly_reviews: { present: true, truncated: false, text: '周检一段' },
          },
          text: '',
        })
      }
      if (String(path).includes('/cards/due')) {
        return Promise.resolve({ data: { count: 0, cards: [] }, text: '' })
      }
      return Promise.resolve({ data: { key: 'demo', modules: detailModules }, text: '' })
    })
    render(<PathCard paths={samplePaths} date="2026-12-16" />)
    fireEvent.click(screen.getByRole('button', { name: '查看 演示路径 详情' }))
    await waitFor(() => expect(api.life).toHaveBeenCalled())
    expect(api.life.mock.calls.some((c) => c[0] === 'paths/demo/docs')).toBe(true)
    expect(await screen.findByText('地图摘要')).toBeTruthy()
    expect(screen.getByText('选材一行')).toBeTruthy()
    expect(screen.getByText('周检一段')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '关闭详情' }))
    await waitFor(() => expect(screen.queryByText('地图摘要')).toBeNull())
  })

  it('expands module tree via path detail API', async () => {
    api.life.mockImplementation((path) => {
      if (String(path).includes('/cards/due')) {
        return Promise.resolve({ data: { count: 0, cards: [] }, text: '' })
      }
      return Promise.resolve({ data: { key: 'demo', modules: detailModules }, text: '' })
    })
    render(<PathCard paths={[samplePaths[0]]} date="2026-12-16" />)
    fireEvent.click(screen.getByRole('button', { name: '展开模块树' }))
    await waitFor(() => expect(api.life.mock.calls.some((c) => c[0] === 'paths/demo')).toBe(true))
    expect(api.life.mock.calls.some((c) => c[0] === 'paths/demo')).toBe(true)
    expect(await screen.findByText(/M01 基础/)).toBeTruthy()
    expect(screen.getByText(/U02 乙/)).toBeTruthy()
    // readonly: no checkbox controls
    expect(screen.queryByRole('checkbox')).toBeNull()
  })

  it('shows writable toggles when health.readonly === false', async () => {
    api.life.mockImplementation((path) => {
      if (String(path).includes('/cards/due')) {
        return Promise.resolve({ data: { count: 0, cards: [] }, text: '' })
      }
      return Promise.resolve({ data: { key: 'demo', modules: detailModules }, text: '' })
    })
    api.pathToggle.mockResolvedValue({ done: true, redo: true, written: true })
    render(
      <PathCard paths={[samplePaths[0]]} date="2026-12-16" health={{ readonly: false }} />,
    )
    fireEvent.click(screen.getByRole('button', { name: '展开模块树' }))
    const box = await screen.findByRole('checkbox', { name: /勾选 M01-U02/ })
    expect(box).toBeTruthy()
    fireEvent.click(box)
    await waitFor(() => expect(api.pathToggle).toHaveBeenCalled())
    expect(api.pathToggle.mock.calls[0][0]).toBe('demo')
    expect(api.pathToggle.mock.calls[0][1]).toMatchObject({
      module_id: 'M01',
      unit_id: 'U02',
      done: true,
      dry_run: false,
    })

    api.pathToggle.mockResolvedValue({ done: true, redo: false, written: true })
    fireEvent.click(screen.getByRole('button', { name: /取消薄弱 M01-U02/ }))
    await waitFor(() => expect(api.pathToggle).toHaveBeenCalledTimes(2))
    expect(api.pathToggle.mock.calls[1][1]).toMatchObject({
      redo: false,
      dry_run: false,
    })
  })
})
