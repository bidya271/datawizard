import { useEffect, useMemo, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import {
  listDashboards,
  createDashboard,
  updateDashboard,
  deleteDashboard,
  deleteDashboardWidget,
  refreshDashboard,
  refreshDashboardWidget,
  reorderDashboardWidgets,
  updateDashboardWidget,
  listAllKnowledgeBases,
} from '../api'
import { buildChartOption } from '../utils/charts'
import AppDialog from '../components/AppDialog'
import './Pages.css'

const CHART_TYPES = ['auto', 'bar', 'line', 'area', 'pie']
const SIZE_ICONS = { small: '◱', medium: '◧', large: '◼' }
const THEME_OPTIONS = [
  { value: 'mono', label: 'Professional' },
  { value: 'slate', label: 'Slate' },
  { value: 'ocean', label: 'Ocean' },
  { value: 'forest', label: 'Forest' },
  { value: 'sand', label: 'Sand' },
  { value: 'neon', label: 'Neon (legacy)' },
  { value: 'sunset', label: 'Sunset (legacy)' },
  { value: 'emerald', label: 'Emerald (legacy)' },
]

function timeAgoText(iso, tick = 0) { // tick dependency to force periodic recompute
  void tick
  if (!iso) return 'never'
  const ms = Date.now() - new Date(iso).getTime()
  if (!Number.isFinite(ms) || ms < 0) return 'just now'
  const sec = Math.floor(ms / 1000)
  if (sec < 5) return 'just now'
  if (sec < 60) return `${sec}s ago`
  const min = Math.floor(sec / 60)
  if (min < 60) return `${min}m ago`
  const hr = Math.floor(min / 60)
  if (hr < 24) return `${hr}h ago`
  const day = Math.floor(hr / 24)
  return `${day}d ago`
}

export default function Dashboards() {
  const [dashboards, setDashboards] = useState([])
  const [knowledgeBases, setKnowledgeBases] = useState([])
  const [selectedId, setSelectedId] = useState('')
  const [newName, setNewName] = useState('')
  const [newDesc, setNewDesc] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [refreshingDash, setRefreshingDash] = useState(false)
  const [refreshingWidgetId, setRefreshingWidgetId] = useState('')
  const [timeTick, setTimeTick] = useState(0)
  const [createOpen, setCreateOpen] = useState(false)
  const [dragWidgetId, setDragWidgetId] = useState('')
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [updatingTheme, setUpdatingTheme] = useState(false)
  const [updatingWidgetChartId, setUpdatingWidgetChartId] = useState('')
  const [dialog, setDialog] = useState({
    open: false,
    mode: '', // rename|delete
    value: '',
  })

  useEffect(() => {
    ;(async () => {
      try {
        const [dbs, kbPayload] = await Promise.all([listDashboards(), listAllKnowledgeBases()])
        const items = Array.isArray(dbs) ? dbs : []
        setDashboards(items)
        setKnowledgeBases(Array.isArray(kbPayload?.items) ? kbPayload.items : [])
        if (items.length > 0) setSelectedId(items[0].id)
      } catch (err) {
        setError(err.message || 'Failed to load dashboards')
      }
    })()
  }, [])

  useEffect(() => {
    const id = window.setInterval(() => setTimeTick(v => v + 1), 10000)
    return () => window.clearInterval(id)
  }, [])

  const selected = useMemo(
    () => dashboards.find(d => d.id === selectedId) || null,
    [dashboards, selectedId]
  )

  const kbNameById = useMemo(() => {
    const map = {}
    for (const kb of knowledgeBases) {
      map[kb.id] = kb?.name || 'Knowledge Base'
    }
    return map
  }, [knowledgeBases])

  async function refreshDashboards(preferId = selectedId) {
    const [dbs, kbPayload] = await Promise.all([listDashboards(), listAllKnowledgeBases()])
    const items = Array.isArray(dbs) ? dbs : []
    setKnowledgeBases(Array.isArray(kbPayload?.items) ? kbPayload.items : [])
    setDashboards(items)
    if (!items.length) {
      setSelectedId('')
      return
    }
    if (preferId && items.some(d => d.id === preferId)) {
      setSelectedId(preferId)
    } else {
      setSelectedId(items[0].id)
    }
  }

  async function handleCreate(e) {
    e.preventDefault()
    if (!newName.trim()) return
    setError('')
    setLoading(true)
    try {
      const created = await createDashboard(newName.trim(), newDesc.trim(), 'mono')
      setNewName('')
      setNewDesc('')
      setCreateOpen(false)
      await refreshDashboards(created.id)
    } catch (err) {
      setError(err.message || 'Could not create dashboard')
    } finally {
      setLoading(false)
    }
  }

  function handleRename() {
    if (!selected) return
    setDialog({ open: true, mode: 'rename', value: selected.name || '' })
  }

  async function confirmRenameDashboard() {
    if (!selected) return
    const name = dialog.value.trim()
    if (!name) return
    setError('')
    try {
      await updateDashboard(selected.id, { name })
      await refreshDashboards(selected.id)
      setDialog({ open: false, mode: '', value: '' })
    } catch (err) {
      setError(err.message || 'Could not update dashboard')
    }
  }

  function handleDeleteDashboard() {
    if (!selected) return
    setDialog({ open: true, mode: 'delete', value: '' })
  }

  async function confirmDeleteDashboard() {
    if (!selected) return
    setError('')
    try {
      await deleteDashboard(selected.id)
      await refreshDashboards()
      setDialog({ open: false, mode: '', value: '' })
    } catch (err) {
      setError(err.message || 'Could not delete dashboard')
    }
  }

  async function handleDeleteWidget(widgetId) {
    if (!selected) return
    setError('')
    try {
      await deleteDashboardWidget(selected.id, widgetId)
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not remove widget')
    }
  }

  async function handleRefreshDashboard() {
    if (!selected) return
    setError('')
    setRefreshingDash(true)
    try {
      await refreshDashboard(selected.id)
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not refresh dashboard')
    } finally {
      setRefreshingDash(false)
    }
  }

  async function handleRefreshWidget(widgetId) {
    if (!selected) return
    setError('')
    setRefreshingWidgetId(widgetId)
    try {
      await refreshDashboardWidget(selected.id, widgetId)
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not refresh widget')
    } finally {
      setRefreshingWidgetId('')
    }
  }

  async function handleMoveWidget(dragId, targetId) {
    if (!selected || !dragId || !targetId || dragId === targetId) return
    const currentWidgets = [...(selected.widgets || [])]
    const from = currentWidgets.findIndex(w => w.id === dragId)
    const to = currentWidgets.findIndex(w => w.id === targetId)
    if (from < 0 || to < 0) return
    const [moved] = currentWidgets.splice(from, 1)
    currentWidgets.splice(to, 0, moved)

    setDashboards(prev => prev.map(d => (
      d.id === selected.id ? { ...d, widgets: currentWidgets } : d
    )))
    try {
      await reorderDashboardWidgets(selected.id, currentWidgets.map(w => w.id))
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not reorder widgets')
      await refreshDashboards(selected.id)
    }
  }

  async function handleResizeWidget(widgetId, size) {
    if (!selected) return
    try {
      await updateDashboardWidget(selected.id, widgetId, { size })
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not resize widget')
    }
  }

  async function handleChartTypeChange(widgetId, chartType) {
    if (!selected) return
    setUpdatingWidgetChartId(widgetId)
    try {
      await updateDashboardWidget(selected.id, widgetId, { chart_type: chartType })
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not update chart style')
    } finally {
      setUpdatingWidgetChartId('')
    }
  }

  async function handleThemeChange(theme) {
    if (!selected) return
    setUpdatingTheme(true)
    try {
      await updateDashboard(selected.id, { chart_theme: theme })
      await refreshDashboards(selected.id)
    } catch (err) {
      setError(err.message || 'Could not update dashboard theme')
    } finally {
      setUpdatingTheme(false)
    }
  }

  const effectiveTheme = selected?.chart_theme || 'mono'

  return (
    <div className="page dashboard-page">
      <div className="page-header">
        <div>
          <h1>Dashboards</h1>
          <p className="muted">Flexible dashboards with KB-based widgets and live refresh.</p>
        </div>
        <button type="button" className="dashboard-fab" onClick={() => setCreateOpen(true)} title="Create dashboard">+</button>
      </div>
      {error && <div className="inline-error">{error}</div>}

      {createOpen && (
        <div className="dashboard-modal-overlay" onClick={() => setCreateOpen(false)}>
          <form className="dashboard-modal" onSubmit={handleCreate} onClick={e => e.stopPropagation()}>
            <h3>Create dashboard</h3>
            <label>
              <span>Name</span>
              <input value={newName} onChange={e => setNewName(e.target.value)} placeholder="Revenue Dashboard" />
            </label>
            <label>
              <span>Description (optional)</span>
              <input value={newDesc} onChange={e => setNewDesc(e.target.value)} placeholder="Monthly revenue and growth KPIs" />
            </label>
            <div className="form-actions">
              <button type="submit" className="btn-primary-sm" disabled={loading || !newName.trim()}>
                {loading ? 'Creating…' : 'Create'}
              </button>
              <button type="button" className="btn-secondary" onClick={() => setCreateOpen(false)}>Cancel</button>
            </div>
          </form>
        </div>
      )}
      <AppDialog
        open={dialog.open}
        title={dialog.mode === 'rename' ? 'Rename Dashboard' : 'Delete Dashboard'}
        message={dialog.mode === 'rename' ? 'Update dashboard name.' : `Delete dashboard "${selected?.name || ''}"?`}
        showInput={dialog.mode === 'rename'}
        inputLabel="Dashboard Name"
        inputValue={dialog.value}
        onInputChange={value => setDialog(prev => ({ ...prev, value }))}
        placeholder="Dashboard name"
        onCancel={() => setDialog({ open: false, mode: '', value: '' })}
        onConfirm={dialog.mode === 'rename' ? confirmRenameDashboard : confirmDeleteDashboard}
        confirmText={dialog.mode === 'rename' ? 'Save' : 'Delete'}
        confirmDisabled={dialog.mode === 'rename' ? !dialog.value.trim() : false}
        danger={dialog.mode === 'delete'}
      />

      <div className={`dashboard-layout ${sidebarCollapsed ? 'collapsed' : ''}`}>
        <div className="dashboard-sidebar">
          <div className={`dashboard-sidebar-head ${sidebarCollapsed ? 'collapsed' : ''}`}>
            {!sidebarCollapsed && <h3>My Dashboards</h3>}
            <button
              type="button"
              className="dashboard-collapse-btn"
              onClick={() => setSidebarCollapsed(v => !v)}
              title={sidebarCollapsed ? 'Expand panel' : 'Collapse panel'}
            >
              {sidebarCollapsed ? '»' : '«'}
            </button>
          </div>
          {!sidebarCollapsed && (
            <>
              {dashboards.length === 0 && <p className="empty">No dashboards yet.</p>}
              {dashboards.map(d => (
                <button
                  key={d.id}
                  type="button"
                  className={`dashboard-item ${selectedId === d.id ? 'active' : ''}`}
                  onClick={() => setSelectedId(d.id)}
                >
                  <span>{d.name}</span>
                  <span className="dashboard-count">{(d.widgets || []).length}</span>
                </button>
              ))}
            </>
          )}
        </div>

        <div className={`dashboard-main theme-${effectiveTheme}`}>
          {!selected && <p className="empty">Choose a dashboard to view pinned charts.</p>}
          {selected && (
            <>
              <div className="dashboard-header">
                <div>
                  <h2>{selected.name}</h2>
                  <p className="muted">
                    Last reload {timeAgoText(selected.last_refreshed_at || selected.updated_at, timeTick)}
                  </p>
                  {selected.description && <p className="muted">{selected.description}</p>}
                </div>
                <div className="header-actions">
                  <select
                    className="conn-select"
                    value={effectiveTheme}
                    onChange={e => handleThemeChange(e.target.value)}
                    disabled={updatingTheme}
                  >
                    {THEME_OPTIONS.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
                  </select>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={handleRefreshDashboard}
                    disabled={refreshingDash}
                    title={refreshingDash ? 'Reloading dashboard' : 'Reload all widgets'}
                    aria-label={refreshingDash ? 'Reloading dashboard' : 'Reload all widgets'}
                  >
                    ⟳
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={handleRename}
                    title="Rename dashboard"
                    aria-label="Rename dashboard"
                  >
                    ✎
                  </button>
                  <button
                    type="button"
                    className="icon-btn danger"
                    onClick={handleDeleteDashboard}
                    title="Delete dashboard"
                    aria-label="Delete dashboard"
                  >
                    🗑
                  </button>
                </div>
              </div>

              {(selected.widgets || []).length === 0 && (
                <div className="empty-state">
                  <p>No widgets pinned yet.</p>
                  <p className="muted">Go to Ask and pin chartable query responses here.</p>
                </div>
              )}

              <div className="dashboard-grid">
                {(selected.widgets || []).map(widget => {
                  const chart = buildChartOption(
                    widget.columns || [],
                    widget.metrics || [],
                    widget.chart_type || 'auto',
                    effectiveTheme
                  )
                  return (
                    <div
                      className={`dashboard-widget widget-${widget.size || 'medium'} ${dragWidgetId === widget.id ? 'dragging' : ''}`}
                      key={widget.id}
                      draggable
                      onDragStart={() => setDragWidgetId(widget.id)}
                      onDragEnd={() => setDragWidgetId('')}
                      onDragOver={e => e.preventDefault()}
                      onDrop={() => handleMoveWidget(dragWidgetId, widget.id)}
                    >
                      <div className="dashboard-widget-head">
                        <div>
                          <div className="dashboard-widget-title">{widget.title || widget.question}</div>
                          <div className="dashboard-widget-meta">
                            {kbNameById[widget.kb_id] || widget.kb_name || 'Knowledge Base'} • reloaded {timeAgoText(widget.last_refreshed_at || widget.created_at, timeTick)}
                          </div>
                        </div>
                        <div className="header-actions">
                          <select
                            className="conn-select widget-chart-select"
                            value={widget.chart_type || 'auto'}
                            onChange={e => handleChartTypeChange(widget.id, e.target.value)}
                            disabled={updatingWidgetChartId === widget.id}
                          >
                            {CHART_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
                          </select>
                          <div className="widget-size-controls">
                            {['small', 'medium', 'large'].map(size => (
                              <button
                                key={size}
                                type="button"
                                className={`size-btn ${String(widget.size || 'medium') === size ? 'active' : ''}`}
                                onClick={() => handleResizeWidget(widget.id, size)}
                                title={`Set ${size} size`}
                                aria-label={`Set ${size} size`}
                              >
                                {SIZE_ICONS[size]}
                              </button>
                            ))}
                          </div>
                          <button
                            type="button"
                            className="icon-btn"
                            onClick={() => handleRefreshWidget(widget.id)}
                            disabled={refreshingWidgetId === widget.id}
                            title={refreshingWidgetId === widget.id ? 'Reloading widget' : 'Reload widget'}
                            aria-label={refreshingWidgetId === widget.id ? 'Reloading widget' : 'Reload widget'}
                          >
                            ⟳
                          </button>
                          <button
                            type="button"
                            className="icon-btn danger"
                            onClick={() => handleDeleteWidget(widget.id)}
                            title="Remove widget"
                            aria-label="Remove widget"
                          >
                            🗑
                          </button>
                        </div>
                      </div>
                      {widget.error && <div className="inline-error">{widget.error}</div>}
                      {chart && (
                        <div className="chart-wrap">
                          <ReactECharts
                            option={chart}
                            style={{ height: widget.size === 'large' ? 420 : widget.size === 'small' ? 240 : 320 }}
                          />
                        </div>
                      )}
                      {!!widget.query && (
                        <details className="widget-details">
                          <summary>Query</summary>
                          <pre className="code-block query-wrap">{widget.query}</pre>
                        </details>
                      )}
                    </div>
                  )
                })}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
