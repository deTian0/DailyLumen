import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { PayloadPreviewModal } from './PayloadPreviewModal'

vi.mock('../lib/api', () => ({
  api: {
    llmPayloadPreview: vi.fn(),
    llmPayloadDecide: vi.fn(),
  },
  errText: (e) => e?.message || String(e),
}))

import { api } from '../lib/api'

describe('PayloadPreviewModal', () => {
  beforeEach(() => {
    api.llmPayloadPreview.mockReset()
    api.llmPayloadDecide.mockReset()
  })

  it('loads redacted preview and approves', async () => {
    api.llmPayloadPreview.mockResolvedValue({
      token: 'tok1',
      redacted: 'hello [PHONE]',
      purpose: 'vision',
      meta: {},
      expires_in: 300,
      note: '已脱敏',
    })
    api.llmPayloadDecide.mockResolvedValue({ approved: true, redacted_len: 12 })
    const onApproved = vi.fn()
    const onClose = vi.fn()
    render(
      <PayloadPreviewModal
        open
        text="hello 13900001111"
        purpose="vision"
        onApproved={onApproved}
        onClose={onClose}
      />,
    )
    await waitFor(() => expect(screen.getByText(/hello \[PHONE\]/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '确认发送' }))
    await waitFor(() => expect(onApproved).toHaveBeenCalled())
    expect(api.llmPayloadDecide).toHaveBeenCalledWith({ token: 'tok1', approve: true })
  })

  it('reject calls onRejected', async () => {
    api.llmPayloadPreview.mockResolvedValue({
      token: 'tok2',
      redacted: 'x',
      purpose: 'llm',
      meta: {},
      expires_in: 300,
      note: 'n',
    })
    api.llmPayloadDecide.mockRejectedValue({ code: 'payload_rejected', message: 'no' })
    const onRejected = vi.fn()
    render(
      <PayloadPreviewModal
        open
        text="x"
        onRejected={onRejected}
        onClose={vi.fn()}
      />,
    )
    await waitFor(() => expect(screen.getByRole('button', { name: '拒绝发送' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '拒绝发送' }))
    await waitFor(() => expect(onRejected).toHaveBeenCalled())
  })
})
