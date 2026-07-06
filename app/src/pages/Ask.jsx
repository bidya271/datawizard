import { useEffect, useState, useRef, useMemo } from 'react'
import { useLocation } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import ReactECharts from 'echarts-for-react'
import {
  askQuestionByKnowledgeBase,
  listDashboards,
  createDashboard,
  addDashboardWidget,
  listAllKnowledgeBases,
  forceResolveEnumsByKnowledgeBase,
} from '../api'
import { buildChartOption, findLabelAndNumeric } from '../utils/charts'
import AppDialog from '../components/AppDialog'
import './Pages.css'

const STORAGE_KEY = 'data_plumber_selected_kb'
const RESUME_KEY = 'data_plumber_resume_history_item'
const CHART_TYPES = ['auto', 'bar', 'line', 'area', 'pie']

function ChartTypeIcon({ type }) {
  if (type === 'bar') {
    return (
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <rect x="2" y="8" width="2.5" height="6" rx="0.8" />
        <rect x="6.75" y="5" width="2.5" height="9" rx="0.8" />
        <rect x="11.5" y="3" width="2.5" height="11" rx="0.8" />
      </svg>
    )
  }
  if (type === 'line') {
    return (
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <polyline points="2,11.5 6,7.5 9,9.5 14,4.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="2" cy="11.5" r="1" />
        <circle cx="6" cy="7.5" r="1" />
        <circle cx="9" cy="9.5" r="1" />
        <circle cx="14" cy="4.5" r="1" />
      </svg>
    )
  }
  if (type === 'area') {
    return (
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M2 12.5L5.5 8.5L8.5 10L14 4.5V13.5H2Z" fill="currentColor" opacity="0.25" />
        <polyline points="2,12.5 5.5,8.5 8.5,10 14,4.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    )
  }
  if (type === 'pie') {
    return (
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M8 2a6 6 0 1 0 6 6H8Z" />
        <path d="M9 2.1A6 6 0 0 1 13.9 7H9Z" fill="var(--bg-deep)" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M2.5 8A5.5 5.5 0 1 1 8 13.5V15" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M5.7 10.8l2.3 2.3 3.8-3.8" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function ForceEnumIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3 13l3-3m0 0L4.6 8.6 10.8 2.4a1.8 1.8 0 0 1 2.6 2.6L7.2 11.2 6 10Z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M12.5 10.5h1m-0.5-0.5v1m-8-8h1m-0.5-0.5v1" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  )
}

function CheckIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3.2 8.2l3 3 6.6-6.6" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function detectRequestedChartType(text) {
  const q = (text || '').toLowerCase()
  if (!q) return null
  if (q.includes('pie')) return 'pie'
  if (q.includes('donut') || q.includes('doughnut')) return 'pie'
  if (q.includes('area')) return 'area'
  if (q.includes('line')) return 'line'
  if (q.includes('bar')) return 'bar'
  return null
}

export default function Ask() {
  const location = useLocation()
  const [selectedKb, setSelectedKb] = useState(() => {
    try {
      return typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) || '' : ''
    } catch {
      return ''
    }
  })
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [dashboards, setDashboards] = useState([])
  const [knowledgeBases, setKnowledgeBases] = useState([])
  const [pinByIndex, setPinByIndex] = useState({})
  const [forceEnumByIndex, setForceEnumByIndex] = useState({})
  const [pinError, setPinError] = useState('')
  const [creatingDash, setCreatingDash] = useState(false)
  const [newDashDialog, setNewDashDialog] = useState({ open: false, value: '' })
  const chatEnd = useRef()
  const kbOptions = useMemo(
    () => (knowledgeBases || []).filter(kb => kb.has_definitions),
    [knowledgeBases]
  )
  const selectedKbItem = useMemo(
    () => (knowledgeBases || []).find(kb => kb.id === selectedKb) || null,
    [knowledgeBases, selectedKb]
  )

  useEffect(() => {
    (async () => {
      try {
        const kbPayload = await listAllKnowledgeBases()
        const kbItems = Array.isArray(kbPayload?.items) ? kbPayload.items : []
        setKnowledgeBases(kbItems)
        const ready = kbItems.filter(kb => kb.has_definitions)
        const savedId = (typeof localStorage !== 'undefined' && localStorage.getItem(STORAGE_KEY)) || ''
        if (savedId && ready.some(kb => kb.id === savedId)) {
          setSelectedKb(savedId)
        } else if (ready.length > 0) {
          setSelectedKb(ready[0].id)
        }
      } catch {}
    })()
  }, [])

  useEffect(() => {
    ;(async () => {
      try {
        const [items, kbPayload] = await Promise.all([listDashboards(), listAllKnowledgeBases()])
        setDashboards(Array.isArray(items) ? items : [])
        setKnowledgeBases(Array.isArray(kbPayload?.items) ? kbPayload.items : [])
      } catch {
        setDashboards([])
        setKnowledgeBases([])
      }
    })()
  }, [])

  useEffect(() => {
    if (selectedKb) {
      try {
        localStorage.setItem(STORAGE_KEY, selectedKb)
      } catch {}
    }
    setPinError('')
  }, [selectedKb])

  useEffect(() => { chatEnd.current?.scrollIntoView({ behavior: 'smooth' }) }, [history, loading])

  useEffect(() => {
    let resumeItem = location.state?.resumeHistoryItem || null
    if (!resumeItem) {
      try {
        const raw = localStorage.getItem(RESUME_KEY)
        if (raw) resumeItem = JSON.parse(raw)
      } catch {}
    }
    if (!resumeItem || !resumeItem.connection_id) return
    const matchKb = (knowledgeBases || []).find(kb => kb.connection_id === resumeItem.connection_id && kb.has_definitions)
    if (matchKb) setSelectedKb(matchKb.id)
    setHistory([
      { role: 'user', text: resumeItem.question || '' },
      {
        role: 'assistant',
        question: resumeItem.question,
        query: resumeItem.query || null,
        metrics: resumeItem.metrics || [],
        columns: resumeItem.columns || [],
        analysis: resumeItem.analysis || '',
        error: resumeItem.error || null,
        chartType: 'auto',
      },
    ])
    try { localStorage.removeItem(RESUME_KEY) } catch {}
  }, [location.state, knowledgeBases])

  async function refreshDashboards() {
    const [items, kbPayload] = await Promise.all([listDashboards(), listAllKnowledgeBases()])
    setDashboards(Array.isArray(items) ? items : [])
    setKnowledgeBases(Array.isArray(kbPayload?.items) ? kbPayload.items : [])
  }

  async function handleCreateDashboardFromAsk() {
    setNewDashDialog({ open: true, value: '' })
  }

  async function confirmCreateDashboardFromAsk() {
    const name = newDashDialog.value.trim()
    if (!name) return
    setPinError('')
    setCreatingDash(true)
    try {
      await createDashboard(name, '')
      await refreshDashboards()
      setNewDashDialog({ open: false, value: '' })
    } catch (err) {
      setPinError(err.message || 'Could not create dashboard')
    } finally {
      setCreatingDash(false)
    }
  }

  async function handlePinToDashboard(messageIndex, message) {
    const pinState = pinByIndex[messageIndex] || {}
    const dashboardId = pinState.dashboardId || dashboards[0]?.id
    const kbId = selectedKb
    if (!dashboardId) {
      setPinError('Create a dashboard first, then pin this chart.')
      return
    }
    if (!kbId) {
      setPinError('Select a knowledge base before pinning.')
      return
    }
    setPinError('')
    setPinByIndex(prev => ({
      ...prev,
      [messageIndex]: { ...pinState, saving: true },
    }))
    try {
      await addDashboardWidget(dashboardId, {
        kb_id: kbId,
        question: message.question || 'Pinned query',
        query: message.query || null,
        analysis: message.analysis || '',
        columns: message.columns || [],
        metrics: message.metrics || [],
        chart_type: message.chartType || 'auto',
        title: (pinState.title || message.question || '').trim() || null,
      })
      setPinByIndex(prev => ({
        ...prev,
        [messageIndex]: { ...pinState, saving: false, pinned: true },
      }))
      await refreshDashboards()
    } catch (err) {
      setPinByIndex(prev => ({
        ...prev,
        [messageIndex]: { ...pinState, saving: false, pinned: false },
      }))
      setPinError(err.message || 'Could not pin this response.')
    }
  }

  async function forceEnumFromKnowledgeBaseSources(messageIndex, message) {
    if (!selectedKb) {
      setPinError('Select a knowledge base first.')
      return
    }
    if (!message?.metrics?.length) {
      setPinError('No result rows available for enum conversion.')
      return
    }
    setPinError('')
    setForceEnumByIndex(prev => ({
      ...prev,
      [messageIndex]: { ...(prev[messageIndex] || {}), loading: true },
    }))
    try {
      const resolved = await forceResolveEnumsByKnowledgeBase(selectedKb, {
        metrics: message.metrics || [],
        columns: message.columns || [],
        query: message.query || null,
        analysis: message.analysis || '',
      })
      setHistory(prev => prev.map((entry, idx) => (
        idx === messageIndex
          ? {
              ...entry,
              metrics: resolved?.metrics || entry.metrics || [],
              columns: resolved?.columns || entry.columns || [],
              enum_labels_resolved: Boolean(entry.enum_labels_resolved || resolved?.enum_labels_resolved),
            }
          : entry
      )))
      if (!resolved?.enum_labels_resolved) {
        setPinError('No enum mapping match found from uploaded enum.json / KB schema for this result.')
      }
      setForceEnumByIndex(prev => ({
        ...prev,
        [messageIndex]: {
          ...(prev[messageIndex] || {}),
          loading: false,
          applied: Boolean(resolved?.enum_labels_resolved),
        },
      }))
    } catch (err) {
      setForceEnumByIndex(prev => ({
        ...prev,
        [messageIndex]: { ...(prev[messageIndex] || {}), loading: false },
      }))
      setPinError(err.message || 'Could not force enum conversion from KB sources.')
    }
  }

  async function submitQuestion(q) {
    if (!q.trim() || !selectedKb) return
    setHistory(prev => [...prev, { role: 'user', text: q }])

    const requestedChartType = detectRequestedChartType(q)
    if (requestedChartType) {
      setHistory(prev => {
        const next = [...prev]
        let applied = false
        for (let i = next.length - 1; i >= 0; i -= 1) {
          const msg = next[i]
          if (msg.role !== 'assistant' || !msg.metrics?.length) continue
          const canBuild = !!findLabelAndNumeric(msg.columns || [], msg.metrics || [])
          if (!canBuild) break
          next[i] = { ...msg, chartType: requestedChartType }
          applied = true
          break
        }
        return [...next, {
          role: 'assistant',
          analysis: applied
            ? `Updated the chart to **${requestedChartType}** as requested.`
            : 'I could not find a recent chartable result to update. Ask a question first, then request a chart type.',
        }]
      })
      return
    }

    setLoading(true)
    try {
      const result = await askQuestionByKnowledgeBase(selectedKb, q)
      setHistory(prev => [...prev, { role: 'assistant', chartType: 'auto', ...result }])
    } catch (err) {
      setHistory(prev => [...prev, { role: 'assistant', error: err.message }])
    } finally { setLoading(false) }
  }

  async function handleAsk(e) {
    e.preventDefault()
    if (!input.trim() || !selectedKb) return
    const q = input.trim()
    setInput('')
    await submitQuestion(q)
  }

  const readyKbs = kbOptions

  return (
    <div className="page ask-page">
      <div className="page-header">
        <div>
          <h1>Ask your data</h1>
          <p className="muted">Select a knowledge base and ask business questions in natural language.</p>
        </div>
        <div className="header-actions">
          <select className="conn-select" value={selectedKb} onChange={e => setSelectedKb(e.target.value)}>
            <option value="">Select knowledge base…</option>
            {readyKbs.map(kb => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn-secondary"
            onClick={handleCreateDashboardFromAsk}
            disabled={creatingDash}
          >
            {creatingDash ? 'Creating…' : 'New Dashboard'}
          </button>
        </div>
      </div>
      {pinError && <div className="inline-error">{pinError}</div>}
      <AppDialog
        open={newDashDialog.open}
        title="Create Dashboard"
        message="Enter a name for the new dashboard."
        showInput
        inputLabel="Dashboard Name"
        inputValue={newDashDialog.value}
        onInputChange={value => setNewDashDialog(prev => ({ ...prev, value }))}
        placeholder="Revenue Dashboard"
        onCancel={() => setNewDashDialog({ open: false, value: '' })}
        onConfirm={confirmCreateDashboardFromAsk}
        confirmText={creatingDash ? 'Creating...' : 'Create'}
        confirmDisabled={creatingDash || !newDashDialog.value.trim()}
      />

      {readyKbs.length === 0 && (
        <div className="empty-state">
          <p>No knowledge bases with definitions yet.</p>
          <p className="muted">Go to <strong>Knowledge Base</strong> and generate/save definitions first.</p>
        </div>
      )}

      <div className="chat-container">
        {history.length === 0 && readyKbs.length > 0 && (
          <div className="chat-placeholder">Ask a business question to get started.</div>
        )}

        {history.map((item, i) => (
          <div key={i} className={`message ${item.role}`}>
            {item.role === 'user' && <div className="bubble user-bubble">{item.text}</div>}
            {item.role === 'assistant' && (
              <div className="assistant-block">
                {item.error && <div className="error-text">{typeof item.error === 'string' ? item.error : 'An error occurred'}</div>}
                {item.query && (
                  <div className="result-section">
                    <div className="result-label-row">
                      <span className="result-label">SQL Query</span>
                      {item.enum_labels_resolved && (
                        <span className="ask-enum-badge" title="Enum labels were auto-resolved using semantic mapping.">
                          Enum labels resolved
                        </span>
                      )}
                    </div>
                    <pre className="code-block">{item.query}</pre>
                  </div>
                )}
                {item.metrics?.length > 0 && (() => {
                  const chart = buildChartOption(item.columns, item.metrics, item.chartType || 'auto')
                  return chart ? (
                    <div className="result-section">
                      <span className="result-label">Chart</span>
                      <div className="chart-controls">
                        {CHART_TYPES.map(type => (
                          <button
                            key={type}
                            type="button"
                            className={`chart-type-btn ${(item.chartType || 'auto') === type ? 'active' : ''}`}
                            title={`Show ${type} chart`}
                            aria-label={`Show ${type} chart`}
                            onClick={() => {
                              setHistory(prev => prev.map((entry, idx) => (
                                idx === i ? { ...entry, chartType: type } : entry
                              )))
                            }}
                          >
                            <ChartTypeIcon type={type} />
                            <span>{type}</span>
                          </button>
                        ))}
                        <button
                          type="button"
                          className={`icon-btn ask-force-enum-icon ${forceEnumByIndex[i]?.applied ? 'active' : ''}`}
                          onClick={() => forceEnumFromKnowledgeBaseSources(i, item)}
                          disabled={Boolean(forceEnumByIndex[i]?.loading)}
                          title={forceEnumByIndex[i]?.applied ? 'Enum labels resolved from KB/source mappings' : 'Force enum labels from uploaded enum.json and KB schema'}
                          aria-label="Force enum labels"
                        >
                          {forceEnumByIndex[i]?.applied ? <CheckIcon /> : <ForceEnumIcon />}
                        </button>
                      </div>
                      <div className="chart-wrap">
                        <ReactECharts option={chart} style={{ height: 300 }} />
                      </div>
                      <div className="pin-controls">
                        <select
                          className="conn-select"
                          value={pinByIndex[i]?.dashboardId || dashboards[0]?.id || ''}
                          onChange={e => setPinByIndex(prev => ({
                            ...prev,
                            [i]: { ...(prev[i] || {}), dashboardId: e.target.value, pinned: false },
                          }))}
                        >
                          {dashboards.length === 0 && <option value="">No dashboards</option>}
                          {dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                        </select>
                        <input
                          type="text"
                          className="pin-title-input"
                          placeholder="Widget title (optional)"
                          value={pinByIndex[i]?.title || ''}
                          onChange={e => setPinByIndex(prev => ({
                            ...prev,
                            [i]: { ...(prev[i] || {}), title: e.target.value, pinned: false },
                          }))}
                        />
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={pinByIndex[i]?.saving || dashboards.length === 0 || !selectedKb}
                          onClick={() => handlePinToDashboard(i, item)}
                        >
                          {pinByIndex[i]?.saving ? 'Pinning…' : (pinByIndex[i]?.pinned ? 'Pinned' : 'Pin to Dashboard')}
                        </button>
                      </div>
                    </div>
                  ) : null
                })()}
                {item.metrics?.length > 0 && (
                  <div className="result-section">
                    <span className="result-label">Metrics</span>
                    <div className="table-wrap">
                      <table>
                        <thead><tr>{Object.keys(item.metrics[0]).map(k => <th key={k}>{k}</th>)}</tr></thead>
                        <tbody>
                          {item.metrics.slice(0, 20).map((row, r) => (
                            <tr key={r}>{Object.values(row).map((v, c) => <td key={c}>{String(v ?? '')}</td>)}</tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
                {item.analysis && (
                  <div className="result-section">
                    <span className="result-label">Deep-Dive Analysis</span>
                    <div className="analysis-text"><ReactMarkdown>{item.analysis}</ReactMarkdown></div>
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
        {loading && <div className="message assistant"><div className="typing-indicator">Analyzing…</div></div>}
        <div ref={chatEnd} />
      </div>

      <form className="ask-bar" onSubmit={handleAsk}>
        <input
          type="text"
          placeholder={selectedKb ? 'Ask a question, or say "show this as pie chart"' : 'Select a knowledge base first'}
          value={input}
          onChange={e => setInput(e.target.value)}
          disabled={loading || !selectedKb}
        />
        <button type="submit" className="btn-primary-sm" disabled={loading || !selectedKb || !input.trim()}>Ask</button>
      </form>
    </div>
  )
}
