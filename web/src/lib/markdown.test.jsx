import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { Markdown } from './markdown'

describe('Markdown', () => {
  it('renders headings, lists, tables, and code blocks safely', () => {
    const src = [
      '# 标题',
      '',
      '- 条目 **加粗** 与 `code`',
      '',
      '| 列1 | 列2 |',
      '| --- | --- |',
      '| A | B |',
      '',
      '```',
      '<script>alert(1)</script>',
      '```',
    ].join('\n')
    const { container } = render(<Markdown source={src} />)
    expect(container.querySelector('h2')?.textContent).toBe('标题')
    expect(container.querySelector('strong')?.textContent).toBe('加粗')
    expect(container.querySelector('table tbody tr td')?.textContent).toBe('A')
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('pre')?.textContent).toContain('<script>alert(1)</script>')
  })

  it('renders _italic_ without breaking snake_case identifiers', () => {
    const src = '_本周暂无新实验建议。_ 字段 diet_kcal_avg 不斜体。'
    const { container } = render(<Markdown source={src} />)
    expect(container.querySelector('em')?.textContent).toBe('本周暂无新实验建议。')
    expect(container.textContent).toContain('diet_kcal_avg')
  })
})
