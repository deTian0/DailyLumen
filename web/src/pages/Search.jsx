import { useMemo, useState } from 'react'
import { api } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { ErrorBox, Loading } from '../components/Common'
import { hashQuery } from '../lib/route'

export default function Search() {
  const initial = hashQuery('q') || ''
  const [q, setQ] = useState(initial)
  const [submitted, setSubmitted] = useState(initial)
  const result = useAsync(
    (signal) => (submitted ? api.search({ q: submitted }, { signal }) : Promise.resolve(null)),
    [submitted],
  )
  const hits = useMemo(() => result.data?.hits || [], [result.data])

  return (
    <>
      <header className="topbar">
        <div>
          <h1>全文检索</h1>
          <p className="subtitle">复盘 md / 摘要 · FTS5（可重建 local/search.db）</p>
        </div>
      </header>
      <form
        className="list-toolbar"
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          setSubmitted(q.trim())
        }}
      >
        <label className="search">
          <span className="visually-hidden">关键词</span>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="关键词（中文短词靠 LIKE 回退）"
          />
        </label>
        <button type="submit" className="btn">搜索</button>
      </form>
      {result.error && <ErrorBox error={result.error} onRetry={result.reload} />}
      {submitted && !result.data && !result.error && <Loading label="检索中…" />}
      {result.data && (
        <section className="card">
          <div className="card-h">
            <h2>{result.data.count} 条 · {result.data.tokenizer}</h2>
          </div>
          {!hits.length ? (
            <p className="hint">无命中。可先 CLI：python -m review_tool search --rebuild</p>
          ) : (
            <ul className="task-list">
              {hits.map((h) => (
                <li key={`${h.date}-${h.path}`} className="task">
                  <div className="task-body">
                    <div className="title">{h.date} · {h.title}</div>
                    <div className="sub">{h.snippet}</div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </>
  )
}
