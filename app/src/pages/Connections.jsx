import { useEffect, useState, useRef } from 'react'
import { listConnections, createConnection, testConnection, uploadCsv, deleteConnection, updateConnection } from '../api'
import AppDialog from '../components/AppDialog'
import './Pages.css'

const DB_TYPES = [
  { id: 'postgres', label: 'PostgreSQL' },
  { id: 'mysql', label: 'MySQL' },
  { id: 'bigquery', label: 'Google BigQuery' },
]

const INITIAL_DRAFT = {
  type: 'postgres',
  connection_name: '',
  host: '',
  port: '',
  database: '',
  username: '',
  password: '',
  database_url: '',
  project: '',
  dataset_id: '',
  enum_reference: null,
  enum_reference_name: '',
}

export default function Connections() {
  const [connections, setConnections] = useState([])
  const [showForm, setShowForm] = useState(null) // 'db' | 'csv' | null
  const [step, setStep] = useState(1)
  const [draft, setDraft] = useState(INITIAL_DRAFT)
  const [manualUrl, setManualUrl] = useState(false)
  const [testResult, setTestResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [enumUploadingFor, setEnumUploadingFor] = useState('')
  const [error, setError] = useState(null)
  const [renameDialog, setRenameDialog] = useState({
    open: false,
    connectionId: '',
    value: '',
  })
  const fileRef = useRef()
  const enumFileRefs = useRef({})

  useEffect(() => { refresh() }, [])

  async function refresh() {
    try { setConnections(await listConnections()) } catch {}
  }

  function openDbWizard() {
    setShowForm('db')
    setStep(1)
    setDraft(INITIAL_DRAFT)
    setManualUrl(false)
    setTestResult(null)
    setError(null)
  }

  function buildDatabaseUrl() {
    if (manualUrl && draft.database_url.trim()) return draft.database_url.trim()
    const host = draft.host.trim()
    const port = draft.port.trim()
    const database = draft.database.trim()
    const username = encodeURIComponent(draft.username.trim())
    const password = encodeURIComponent(draft.password)
    if (!host || !port || !database || !username) return ''
    if (draft.type === 'mysql') {
      return `mysql+pymysql://${username}:${password}@${host}:${port}/${database}`
    }
    return `postgresql://${username}:${password}@${host}:${port}/${database}`
  }

  function buildConfigFromDraft() {
    if (draft.type === 'bigquery') {
      return { project: draft.project.trim(), dataset_id: draft.dataset_id.trim() }
    }
    return { database_url: buildDatabaseUrl() }
  }

  function canProceedToTest() {
    if (draft.type === 'bigquery') return !!draft.project.trim()
    if (manualUrl) return !!draft.database_url.trim()
    return !!(draft.host.trim() && draft.port.trim() && draft.database.trim() && draft.username.trim())
  }

  async function handleRunConnectionTest() {
    if (!canProceedToTest()) return
    setError(null)
    setLoading(true)
    setTestResult(null)
    try {
      const result = await testConnection(draft.type, buildConfigFromDraft())
      setTestResult(result)
      if (result.ok) setStep(3)
    } catch (err) {
      setError(err.message)
      setTestResult(null)
    } finally {
      setLoading(false)
    }
  }

  async function handleDbConnect() {
    if (!testResult?.ok) return
    setError(null)
    setLoading(true)
    try {
      await createConnection(
        draft.type,
        buildConfigFromDraft(),
        draft.connection_name || null,
        draft.enum_reference || null
      )
      setShowForm(null)
      setTestResult(null)
      setDraft(INITIAL_DRAFT)
      await refresh()
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  async function handleEnumJsonUpload(e) {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const raw = await file.text()
      const parsed = JSON.parse(raw)
      if (!parsed || (typeof parsed !== 'object' && !Array.isArray(parsed))) {
        throw new Error('Enum reference must be a JSON object or array.')
      }
      setDraft(d => ({
        ...d,
        enum_reference: parsed,
        enum_reference_name: file.name || 'enum-reference.json',
      }))
      setError(null)
    } catch (err) {
      setDraft(d => ({ ...d, enum_reference: null, enum_reference_name: '' }))
      setError(err.message || 'Invalid enum reference JSON file.')
    } finally {
      if (e.target) e.target.value = ''
    }
  }

  async function handleCsvUpload(e) {
    const file = e.target.files?.[0]
    if (!file) return
    setError(null)
    setLoading(true)
    try {
      await uploadCsv(file)
      setShowForm(null)
      await refresh()
    } catch (err) { setError(err.message) }
    finally { setLoading(false); if (fileRef.current) fileRef.current.value = '' }
  }

  async function handleDelete(id) {
    try { await deleteConnection(id); await refresh() } catch {}
  }

  function openRenameConnectionDialog(conn) {
    if (!conn?.id) return
    setRenameDialog({
      open: true,
      connectionId: conn.id,
      value: (conn.name || '').trim(),
    })
  }

  async function confirmRenameConnection() {
    const next = renameDialog.value.trim()
    if (!next) return
    const currentConn = connections.find(c => c.id === renameDialog.connectionId)
    if (!currentConn || next === (currentConn.name || '').trim()) {
      setRenameDialog({ open: false, connectionId: '', value: '' })
      return
    }
    try {
      await updateConnection(renameDialog.connectionId, next)
      await refresh()
      setRenameDialog({ open: false, connectionId: '', value: '' })
    } catch (err) {
      setError(err.message)
    }
  }

  async function handleConnectionEnumJsonUpload(connectionId, e) {
    const file = e.target.files?.[0]
    if (!file || !connectionId) return
    setError(null)
    setEnumUploadingFor(connectionId)
    try {
      const raw = await file.text()
      const parsed = JSON.parse(raw)
      if (!parsed || (typeof parsed !== 'object' && !Array.isArray(parsed))) {
        throw new Error('Enum reference must be a JSON object or array.')
      }
      await updateConnection(connectionId, { enum_reference: parsed })
      await refresh()
    } catch (err) {
      setError(err.message || 'Invalid enum reference JSON file.')
    } finally {
      setEnumUploadingFor('')
      if (e.target) e.target.value = ''
    }
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Databases</h1>
          <p className="muted">Connect your data sources or upload CSV files.</p>
        </div>
        <div className="header-actions">
          <button className="btn-secondary" onClick={() => setShowForm('csv')}>Upload CSV</button>
          <button className="btn-primary-sm" onClick={openDbWizard}>Add Database</button>
        </div>
      </div>

      {error && <div className="inline-error">{error}</div>}

      {showForm === 'db' && (
        <div className="form-card">
          <h3>Interactive Database Setup</h3>
          <div className="wizard-steps">
            <span className={`wizard-step ${step >= 1 ? 'active' : ''}`}>1. Choose Database</span>
            <span className={`wizard-step ${step >= 2 ? 'active' : ''}`}>2. Enter Details + Test</span>
            <span className={`wizard-step ${step >= 3 ? 'active' : ''}`}>3. Save Connection</span>
          </div>

          {step === 1 && (
            <div className="wizard-block">
              <p className="muted">Which database are you connecting?</p>
              <div className="db-choice-list">
                {DB_TYPES.map(t => (
                  <button
                    key={t.id}
                    type="button"
                    className={`db-choice ${draft.type === t.id ? 'selected' : ''}`}
                    onClick={() => setDraft(d => ({ ...d, type: t.id }))}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
              <div className="form-actions">
                <button type="button" className="btn-secondary" onClick={() => setShowForm(null)}>Cancel</button>
                <button type="button" className="btn-primary-sm" onClick={() => setStep(2)}>Next</button>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="wizard-block">
              <label>
                <span>Connection Name</span>
                <input
                  type="text"
                  placeholder="e.g. Billing Prod MySQL"
                  value={draft.connection_name}
                  onChange={e => setDraft(d => ({ ...d, connection_name: e.target.value }))}
                />
              </label>
              {(draft.type === 'postgres' || draft.type === 'mysql') && (
                <>
                  <p className="muted">Enter database details. We will test the connection before saving.</p>
                  <label>
                    <span>Connection Mode</span>
                    <select value={manualUrl ? 'url' : 'parts'} onChange={e => setManualUrl(e.target.value === 'url')}>
                      <option value="parts">Guided fields</option>
                      <option value="url">Paste full URL</option>
                    </select>
                  </label>
                  {!manualUrl ? (
                    <>
                      <label><span>Host</span><input type="text" placeholder="db.example.com" value={draft.host} onChange={e => setDraft(d => ({ ...d, host: e.target.value }))} /></label>
                      <label><span>Port</span><input type="text" placeholder={draft.type === 'mysql' ? '3306' : '5432'} value={draft.port} onChange={e => setDraft(d => ({ ...d, port: e.target.value }))} /></label>
                      <label><span>Database Name</span><input type="text" placeholder="analytics" value={draft.database} onChange={e => setDraft(d => ({ ...d, database: e.target.value }))} /></label>
                      <label><span>Username</span><input type="text" placeholder="readonly_user" value={draft.username} onChange={e => setDraft(d => ({ ...d, username: e.target.value }))} /></label>
                      <label><span>Password</span><input type="password" placeholder="••••••••" value={draft.password} onChange={e => setDraft(d => ({ ...d, password: e.target.value }))} /></label>
                    </>
                  ) : (
                    <label>
                      <span>Database URL</span>
                      <input
                        type="text"
                        placeholder={draft.type === 'mysql' ? 'mysql+pymysql://user:pass@host:3306/db' : 'postgresql://user:pass@host:5432/db'}
                        value={draft.database_url}
                        onChange={e => setDraft(d => ({ ...d, database_url: e.target.value }))}
                      />
                    </label>
                  )}
                </>
              )}

              {draft.type === 'bigquery' && (
                <>
                  <p className="muted">Enter GCP details. Make sure ADC credentials are configured.</p>
                  <label><span>Project ID</span><input type="text" placeholder="my-gcp-project" value={draft.project} onChange={e => setDraft(d => ({ ...d, project: e.target.value }))} /></label>
                  <label><span>Dataset (optional)</span><input type="text" placeholder="analytics" value={draft.dataset_id} onChange={e => setDraft(d => ({ ...d, dataset_id: e.target.value }))} /></label>
                </>
              )}

              {draft.type !== 'csv' && (
                <div className="wizard-enum-upload">
                  <p className="muted">
                    Optional: upload enum reference JSON to enrich schema generation in Knowledge Base.
                  </p>
                  <label>
                    <span>Enum Reference JSON</span>
                    <input type="file" accept=".json,application/json" onChange={handleEnumJsonUpload} />
                  </label>
                  {draft.enum_reference_name && (
                    <div className="test-meta">
                      Loaded: {draft.enum_reference_name}
                      {' '}
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setDraft(d => ({ ...d, enum_reference: null, enum_reference_name: '' }))}
                      >
                        Remove
                      </button>
                    </div>
                  )}
                </div>
              )}

              <div className="form-actions">
                <button type="button" className="btn-secondary" onClick={() => setStep(1)}>Back</button>
                <button type="button" className="btn-secondary" onClick={handleRunConnectionTest} disabled={loading || !canProceedToTest()}>
                  {loading ? 'Testing…' : 'Test Connection'}
                </button>
              </div>

              {testResult && (
                <div className={`test-card ${testResult.ok ? 'success' : 'error'}`}>
                  <div className="test-title">{testResult.ok ? 'Connection successful' : 'Connection failed'}</div>
                  <div className="test-message">{testResult.message}</div>
                  {testResult.table_count !== null && (
                    <div className="test-meta">Discovered {testResult.table_count} table(s)</div>
                  )}
                  {testResult.sample_tables?.length > 0 && (
                    <div className="test-meta">Sample: {testResult.sample_tables.join(', ')}</div>
                  )}
                  {testResult.hints?.length > 0 && (
                    <ul className="test-hints">
                      {testResult.hints.map((h, i) => <li key={i}>{h}</li>)}
                    </ul>
                  )}
                  {!testResult.ok && (
                    <div className="form-actions">
                      <button type="button" className="btn-secondary" onClick={handleRunConnectionTest} disabled={loading}>
                        Retry Test
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {step === 3 && (
            <div className="wizard-block">
              <p className="muted">Connection test passed. Save this connection to start using it.</p>
              <div className="form-actions">
                <button type="button" className="btn-secondary" onClick={() => setStep(2)}>Back</button>
                <button type="button" className="btn-primary-sm" onClick={handleDbConnect} disabled={loading || !testResult?.ok}>
                  {loading ? 'Saving…' : 'Save Connection'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {showForm === 'csv' && (
        <div className="form-card">
          <h3>Upload CSV / TSV</h3>
          <p className="muted">Select a file to upload as a data source.</p>
          <input ref={fileRef} type="file" accept=".csv,.tsv" onChange={handleCsvUpload} />
          <div className="form-actions">
            <button type="button" className="btn-secondary" onClick={() => setShowForm(null)}>Cancel</button>
          </div>
        </div>
      )}

      <div className="conn-list">
        {connections.length === 0 && <p className="empty">No data sources yet. Add a database or upload a CSV to get started.</p>}
        {connections.map(c => (
          <div key={c.id} className="conn-row">
            <div className="conn-type-badge">{c.type}</div>
            <div className="conn-info">
              <span className="conn-name">
                {c.name || (c.type === 'csv' ? (c.config?.filename || 'CSV') : (c.config?.project || c.config?.database_url || c.type))}
              </span>
              {c.type === 'csv' && <span className="conn-meta">{c.config?.rows} rows, {c.config?.columns} cols</span>}
              {c.has_enum_reference && <span className="conn-badge-ok">Enum JSON</span>}
              {c.has_definitions && <span className="conn-badge-ok">Defined</span>}
              {!c.has_definitions && <span className="conn-badge-pending">Needs definition</span>}
            </div>
            <div className="conn-actions">
              {c.type !== 'csv' && (
                <>
                  <input
                    type="file"
                    accept=".json,application/json"
                    ref={el => { enumFileRefs.current[c.id] = el }}
                    style={{ display: 'none' }}
                    onChange={e => handleConnectionEnumJsonUpload(c.id, e)}
                  />
                  <button
                    className="icon-btn"
                    title="Re-upload enum JSON"
                    onClick={() => enumFileRefs.current[c.id]?.click()}
                    disabled={enumUploadingFor === c.id}
                  >
                    {enumUploadingFor === c.id ? '…' : '⇪'}
                  </button>
                </>
              )}
              <button className="icon-btn" title="Rename connection" onClick={() => openRenameConnectionDialog(c)}>✎</button>
              <button className="icon-btn danger" title="Delete connection" onClick={() => handleDelete(c.id)}>🗑</button>
            </div>
          </div>
        ))}
      </div>
      <AppDialog
        open={renameDialog.open}
        title="Rename Connection"
        message="Update connection name."
        showInput
        inputLabel="Connection Name"
        inputValue={renameDialog.value}
        onInputChange={value => setRenameDialog(prev => ({ ...prev, value }))}
        placeholder="Connection name"
        onCancel={() => setRenameDialog({ open: false, connectionId: '', value: '' })}
        onConfirm={confirmRenameConnection}
        confirmText="Save"
        confirmDisabled={!renameDialog.value.trim()}
      />
    </div>
  )
}
