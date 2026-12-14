import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { useAsync, invalidateAsyncCache } from './useAsync'

function Harness({ fn, deps = [], opts }) {
  const { loading, error, data, reload } = useAsync(fn, deps, opts)
  return (
    <div>
      <span data-testid="state">{loading ? 'loading' : error ? `err:${error.message}` : `ok:${data}`}</span>
      <button type="button" onClick={reload}>reload</button>
    </div>
  )
}

describe('useAsync', () => {
  beforeEach(() => invalidateAsyncCache())

  it('aborts in-flight request on unmount and reload', async () => {
    const signals = []
    const fn = vi.fn((signal) => {
      signals.push(signal)
      return new Promise(() => {})
    })
    const { unmount } = render(<Harness fn={fn} />)
    expect(signals).toHaveLength(1)
    expect(signals[0].aborted).toBe(false)

    fireEvent.click(screen.getByText('reload'))
    expect(signals[0].aborted).toBe(true)
    expect(signals).toHaveLength(2)

    unmount()
    expect(signals[1].aborted).toBe(true)
  })

  it('serves cached value within ttlMs and bypasses on reload', async () => {
    let n = 0
    const fn = vi.fn(async () => `v${++n}`)
    const opts = { cacheKey: 'k1', ttlMs: 60_000 }
    const { unmount } = render(<Harness fn={fn} opts={opts} />)
    await waitFor(() => expect(screen.getByTestId('state').textContent).toBe('ok:v1'))
    unmount()

    render(<Harness fn={fn} opts={opts} />)
    expect(screen.getByTestId('state').textContent).toBe('ok:v1')
    expect(fn).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByText('reload'))
    await waitFor(() => expect(screen.getByTestId('state').textContent).toBe('ok:v2'))
    expect(fn).toHaveBeenCalledTimes(2)
  })
})
