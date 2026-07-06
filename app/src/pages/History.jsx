import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import { getHistory, clearHistory, deleteHistoryItem } from '../api'
import AppDialog from '../components/AppDialog'
import './Pages.css'

const RESUME_KEY = 'data_plumber_resume_history_item'

export default function History() {
  const [items, setItems] = useState([])
  const [expanded, setExpanded] = useState(null)
  const [error, setError] = useState('')
  const [dialog, setDialog] = useState({ open: false, mode: '', id: '', question: '' })
  const navigate = useNavigate()

  useEffect(() => { refresh() }, [])

  async function refresh() {
    try { setItems(await getHistory()) } catch {}
  }

  async function handleClear() {
    setError('')
    try { await clearHistory(); setItems([]); setExpanded(null) } catch (e) { setError(e.message || 'Could not clear history') }
  }

  async function handleDelete(id) {
    setError('')
    try {
      await deleteHistoryItem(id)
      setItems(prev => prev.filter(item => item.id !== id))
      if (expanded === id) setExpanded(null)
    } catch (e) {
      setError(e.message || 'Could not delete history item')
    }
  }

  function continueFromHistory(item) {
    try {
      localStorage.setItem(RESUME_KEY, JSON.stringify(item))
    } catch {}
    navigate('/app', { state: { resumeHistoryItem: item } })
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>History</h1>
          <p className="muted">All past queries and analyses.</p>
        </div>
        {items.length > 0 && (
          <div className="header-actions">
            <button
              className="btn-secondary"
              onClick={() => setDialog({ open: true, mode: 'clear', id: '', question: '' })}
            >
              Clear All
            </button>
          </div>
        )}
      </div>
      {error && <div className="inline-error">{error}</div>}
      <AppDialog
        open={dialog.open}
        title={dialog.mode === 'clear' ? 'Clear History' : 'Delete History Item'}
        message={dialog.mode === 'clear'
          ? 'Delete all history items? This cannot be undone.'
          : `Delete this query from history?\n\n"${dialog.question || 'Selected query'}"`}
        onCancel={() => setDialog({ open: false, mode: '', id: '', question: '' })}
        onConfirm={async () => {
          if (dialog.mode === 'clear') await handleClear()
          if (dialog.mode === 'delete' && dialog.id) await handleDelete(dialog.id)
          setDialog({ open: false, mode: '', id: '', question: '' })
        }}
        confirmText={dialog.mode === 'clear' ? 'Clear All' : 'Delete'}
        danger
      />

      {items.length === 0 && <p className="empty">No queries yet. Go to <strong>Ask</strong> and start exploring your data.</p>}

      <div className="history-list">
        {items.map(item => (
          <div key={item.id} className="history-item" onClick={() => continueFromHistory(item)}>
            <div className="history-row">
              <span className="history-q">{item.question}</span>
              <span className="history-time">{new Date(item.created_at).toLocaleString()}</span>
              {item.error && <span className="conn-badge-pending">Error</span>}
              <button
                type="button"
                className="btn-secondary"
                onClick={(e) => {
                  e.stopPropagation()
                  setExpanded(expanded === item.id ? null : item.id)
                }}
              >
                {expanded === item.id ? 'Hide' : 'Details'}
              </button>
              <button
                type="button"
                className="icon-btn danger"
                title="Delete history item"
                aria-label="Delete history item"
                onClick={(e) => {
                  e.stopPropagation()
                  setDialog({
                    open: true,
                    mode: 'delete',
                    id: item.id,
                    question: String(item.question || '').slice(0, 140),
                  })
                }}
              >
                🗑
              </button>
            </div>
            {expanded === item.id && (
              <div className="history-detail">
                {item.query && (
                  <div className="result-section">
                    <span className="result-label">SQL</span>
                    <pre className="code-block">{item.query}</pre>
                  </div>
                )}
                {item.analysis && (
                  <div className="result-section">
                    <span className="result-label">Analysis</span>
                    <div className="analysis-text"><ReactMarkdown>{item.analysis}</ReactMarkdown></div>
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
