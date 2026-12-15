import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ImportPanel } from './ImportPanel'

vi.mock('../lib/api', () => ({
  api: {
    writePlanBody: vi.fn(async () => ({
      action: 'import_files',
      token: 'tok',
      expires_in: 300,
      cli: 'python -m review_tool import --dir /tmp/import --yes',
      preview: {
        dir: '/tmp/import',
        items: [{
          file_hash: 'abc',
          file_name: 'day.json',
          importer: 'generic_json',
          level: 'warn',
          can_apply: true,
          record_count: 2,
          added: [{ date: '2099-01-06', field: 'diet_kcal', value: 1700 }],
          updated: [],
          conflicts: [{
            date: '2099-01-06',
            field: 'sleep_h',
            existing: '6.5',
            incoming: 8,
            chosen_source: 'manual',
            chosen_value: '6.5',
            default: 'keep_existing',
          }],
          skipped: [{ date: '2099-01-06', field: 'sleep_h', reason: 'keep_manual' }],
          findings: [{
            field: 'sleep_h',
            level: 'warn',
            code: 'conflict_existing',
            message: '与已有值冲突',
          }],
          write_fields: { 饮食热量_kcal: 1700 },
        }],
        skipped: [{ path: 'dup.json', reason: 'duplicate_hash' }],
        failed: [],
        deferred: [],
      },
    })),
    writeConfirm: vi.fn(),
  },
  errText: (e) => String(e?.message || e),
}))

describe('ImportPanel', () => {
  it('预览展示新增/冲突/跳过并允许确认', async () => {
    render(<ImportPanel health={{ readonly: false }} toast={() => {}} />)
    expect(screen.getByRole('heading', { name: /文件导入/ })).toBeTruthy()
    screen.getByRole('button', { name: /预览.*导入文件/ }).click()
    expect(await screen.findByText('day.json')).toBeTruthy()
    expect(screen.getByText(/diet_kcal/)).toBeTruthy()
    expect(screen.getByText(/保留已有/)).toBeTruthy()
    expect(screen.getAllByText(/手填/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/哈希去重跳过/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /确认导入/ })).toBeTruthy()
  })

  it('无可写入字段时不展示确认按钮', async () => {
    const { api } = await import('../lib/api')
    api.writePlanBody.mockResolvedValueOnce({
      action: 'import_files',
      token: 'tok2',
      expires_in: 300,
      cli: 'x',
      preview: {
        dir: '/tmp',
        items: [{
          file_name: 'empty.json',
          importer: 'generic_json',
          level: 'ok',
          can_apply: false,
          added: [],
          updated: [],
          conflicts: [],
          skipped: [{ reason: 'empty_parse' }],
          findings: [],
        }],
        skipped: [],
        failed: [],
        deferred: [],
      },
    })
    render(<ImportPanel health={{ readonly: false }} toast={() => {}} />)
    screen.getByRole('button', { name: /预览.*导入文件/ }).click()
    expect(await screen.findByText('empty.json')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /确认导入/ })).toBeNull()
    expect(screen.getByRole('button', { name: /关闭/ })).toBeTruthy()
  })
})
