import { beforeEach, describe, expect, it, vi } from 'vitest'
import { intakeConfirm, intakePreview } from './intakeApi'

const jsonRes = (status, body) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

let fetchMock
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
})

describe('intakeApi', () => {
  it('preview POST /api/intake/preview', async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(200, { preview_token: 't', can_confirm: true, level: 'ok' }))
    const out = await intakePreview({ date: '2099-01-06', kind: 'diet', structured: { 饮食热量_kcal: 1 } })
    expect(out.preview_token).toBe('t')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/intake/preview')
    expect(fetchMock.mock.calls[0][1].method).toBe('POST')
  })

  it('confirm POST /api/intake/confirm', async () => {
    fetchMock.mockResolvedValueOnce(jsonRes(200, { written: true }))
    const out = await intakeConfirm({ preview_token: 't' })
    expect(out.written).toBe(true)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/intake/confirm')
  })
})
