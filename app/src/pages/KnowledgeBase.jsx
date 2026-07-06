import { useEffect, useRef, useState } from 'react'
import {
  listConnections,
  listKnowledgeBases,
  createKnowledgeBase,
  renameKnowledgeBase,
  deleteKnowledgeBase,
  updateKnowledgeBaseSelectedTables,
  getSchemaGraph,
  saveDefinitions,
  getDefinitions,
  startValidationDefinitions,
  getValidationDefinitionsStatus,
  startChunkedDraftDefinitions,
  getChunkedDraftStatus,
} from '../api'
import './Pages.css'

export default function KnowledgeBase() {
  const DRAFT_JOBS_KEY = 'kb.draftJobs.v1'
  const VALIDATION_JOBS_KEY = 'kb.validationJobs.v1'
  const [connections, setConnections] = useState([])
  const [selected, setSelected] = useState(null)
  const [schema, setSchema] = useState(null)
  const [selectedTables, setSelectedTables] = useState([])
  const [masterTableByKb, setMasterTableByKb] = useState({})
  const [schemaGraph, setSchemaGraph] = useState(null)
  const [knowledgeBases, setKnowledgeBases] = useState([])
  const [selectedKbId, setSelectedKbId] = useState(null)
  const [selectorOpen, setSelectorOpen] = useState(false)
  const [yamlDraft, setYamlDraft] = useState('')
  const [loading, setLoading] = useState(false)
  const [validating, setValidating] = useState(false)
  const [error, setError] = useState(null)
  const [saved, setSaved] = useState(false)
  const [validation, setValidation] = useState(null)
  const [draftProgress, setDraftProgress] = useState(null)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [kbListCollapsed, setKbListCollapsed] = useState(false)
  const [schemaPanelCollapsed, setSchemaPanelCollapsed] = useState(false)
  const [tableSearch, setTableSearch] = useState('')
  const [validationProgress, setValidationProgress] = useState(null)
  const [draftJobsByKb, setDraftJobsByKb] = useState(() => {
    try { return JSON.parse(localStorage.getItem(DRAFT_JOBS_KEY) || '{}') || {} } catch { return {} }
  })
  const [validationJobsByKb, setValidationJobsByKb] = useState(() => {
    try { return JSON.parse(localStorage.getItem(VALIDATION_JOBS_KEY) || '{}') || {} } catch { return {} }
  })
  const [draftProgressByKb, setDraftProgressByKb] = useState({})
  const [validationProgressByKb, setValidationProgressByKb] = useState({})
  const [kbGenerationNotes, setKbGenerationNotes] = useState({})
  const draftPollersRef = useRef({})
  const validationPollersRef = useRef({})
  const [kbDialog, setKbDialog] = useState({
    open: false,
    mode: '', // create | rename | delete
    connectionId: '',
    kbId: '',
    value: '',
    title: '',
    message: '',
    confirmText: 'Save',
  })

  const validationTotals = (() => {
    const results = validation?.results || []
    const autoFixedCases = results.filter(item => (item?.assertions || []).some(a => a?.name === 'auto_repair_applied' && a?.passed)).length
    return {
      total: Number(validation?.total || results.length || 0),
      passed: Number(validation?.passed || 0),
      failed: Number(validation?.failed || 0),
      autoFixedCases,
      schemaRepairRounds: Number(validation?.auto_repair_rounds || 0),
    }
  })()

  const validationLiveTotals = (() => {
    if (!validationProgress) return null
    return {
      total: Number(validationProgress.total || 0),
      passed: Number(validationProgress.passed || 0),
      failed: Number(validationProgress.failed || 0),
      autoFixedCases: Number(validationProgress.autoFixedCases || 0),
      schemaRepairRounds: Math.max(0, Number(validationProgress.round || 1) - 1),
    }
  })()
  const isValidationRunning = Boolean(selectedKbId && validationJobsByKb[selectedKbId])
  const selectedMasterTable = selectedKbId ? String(masterTableByKb[selectedKbId] || '').toLowerCase() : ''

  useEffect(() => {
    (async () => {
      try { setConnections(await listConnections()) } catch {}
    })()
  }, [])

  useEffect(() => {
    localStorage.setItem(DRAFT_JOBS_KEY, JSON.stringify(draftJobsByKb))
  }, [draftJobsByKb])

  useEffect(() => {
    localStorage.setItem(VALIDATION_JOBS_KEY, JSON.stringify(validationJobsByKb))
  }, [validationJobsByKb])

  useEffect(() => {
    if (!selectedKbId) {
      setDraftProgress(null)
      setValidationProgress(null)
      return
    }
    setDraftProgress(draftProgressByKb[selectedKbId] || null)
    setValidationProgress(validationProgressByKb[selectedKbId] || null)
  }, [selectedKbId, draftProgressByKb, validationProgressByKb])

  useEffect(() => {
    setValidating(Boolean(selectedKbId && validationJobsByKb[selectedKbId]))
  }, [selectedKbId, validationJobsByKb])

  useEffect(() => {
    if (!selectedKbId) return
    if (!selectedMasterTable) return
    if (!selectedTables.includes(selectedMasterTable)) {
      setMasterTableByKb(prev => ({ ...prev, [selectedKbId]: '' }))
    }
  }, [selectedKbId, selectedTables, selectedMasterTable])

  async function loadKnowledgeBasesForConnection(connectionId) {
    const payload = await listKnowledgeBases(connectionId)
    const items = payload?.items || []
    setKnowledgeBases(items)
    setMasterTableByKb(prev => {
      const next = { ...prev }
      for (const kb of items) {
        const kbId = kb?.id
        if (!kbId) continue
        next[kbId] = String(kb?.master_table || '').toLowerCase() || ''
      }
      return next
    })
    const active = payload?.active_kb_id && items.some(kb => kb.id === payload.active_kb_id)
      ? payload.active_kb_id
      : (items[0]?.id || null)
    setSelectedKbId(active)
    return active
  }

  async function loadDefinitionsForKb(connectionId, kbId) {
    const defs = await getDefinitions(connectionId, kbId)
    if (defs.yaml) {
      setYamlDraft(defs.yaml)
      setSaved(Boolean(defs.saved_yaml) && defs.saved_yaml === defs.yaml)
    } else {
      setYamlDraft('')
      setSaved(false)
    }
    setValidation(defs.validation || null)
    const selectedFromKb = (defs.selected_tables || []).map(t => String(t || '').toLowerCase()).filter(Boolean)
    setSelectedTables(selectedFromKb)
    setMasterTableByKb(prev => ({
      ...prev,
      [kbId]: String(defs?.master_table || '').toLowerCase(),
    }))
    if (kbId) {
      setKbGenerationNotes(prev => ({
        ...prev,
        [kbId]: String(defs?.generation_instructions || ''),
      }))
    }
  }

  async function pollDraftJob(connectionId, kbId, jobId) {
    if (!connectionId || !kbId || !jobId || draftPollersRef.current[kbId] === jobId) return
    draftPollersRef.current[kbId] = jobId
    try {
      while (true) {
        const status = await getChunkedDraftStatus(connectionId, jobId)
        const completed = Number(status.completed_batches || 0)
        const total = Number(status.total_batches || 1)
        const percent = status.status === 'completed'
          ? 100
          : Math.max(0, Math.min(99, Math.round((completed / Math.max(1, total)) * 100)))
        const progress = {
          status: status.status,
          message: status.message || (status.status === 'running' ? 'Generating semantic layer...' : 'Queued...'),
          completed,
          total,
          percent,
          traces: status.llm_traces || [],
        }
        setDraftProgressByKb(prev => ({ ...prev, [kbId]: progress }))
        if (status.status === 'completed' || status.status === 'failed') {
          if (status.status === 'completed') {
            const yaml = String(status.yaml || '')
            if (yaml && selected?.id === connectionId && selectedKbId === kbId) {
              setYamlDraft(yaml)
              setSaved(Boolean(status.saved))
              if (status.validation) setValidation(status.validation)
              else if (!status.saved) setValidation(null)
            }
          } else if (status.error && selected?.id === connectionId && selectedKbId === kbId) {
            setError(status.error)
          }
          setDraftJobsByKb(prev => {
            const next = { ...prev }
            delete next[kbId]
            return next
          })
          break
        }
        await new Promise(resolve => setTimeout(resolve, 1200))
      }
    } catch (err) {
      if (selected?.id === connectionId && selectedKbId === kbId) {
        setError(err.message || 'Failed to track generation progress')
      }
    } finally {
      delete draftPollersRef.current[kbId]
    }
  }

  async function pollValidationJob(connectionId, kbId, jobId) {
    if (!connectionId || !kbId || !jobId || validationPollersRef.current[kbId] === jobId) return
    validationPollersRef.current[kbId] = jobId
    const startedAtMs = Date.now()
    try {
      while (true) {
        const status = await getValidationDefinitionsStatus(connectionId, jobId)
        const elapsedSec = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000))
        const progress = {
          percent: Number(status?.percent || 0),
          message: status?.message || 'Validating...',
          elapsedSec,
          total: Number(status?.total_cases || 0),
          passed: Number(status?.passed || 0),
          failed: Number(status?.failed || 0),
          autoFixedCases: Number(status?.auto_fixed_cases || 0),
          round: Number(status?.round || 1),
          totalRounds: Number(status?.total_rounds || 1),
          currentCaseName: status?.current_case_name || null,
        }
        setValidationProgressByKb(prev => ({ ...prev, [kbId]: progress }))
        if (status?.status === 'completed' || status?.status === 'failed') {
          if (status?.status === 'completed') {
            const result = status?.response
            if (result && selected?.id === connectionId && selectedKbId === kbId) {
              if (result?.yaml && result.yaml !== yamlDraft) {
                setYamlDraft(result.yaml)
                setSaved(false)
              }
              setValidation(result)
            }
          } else if (selected?.id === connectionId && selectedKbId === kbId) {
            setError(status?.error || 'Validation failed')
            setValidation(null)
          }
          setValidationJobsByKb(prev => {
            const next = { ...prev }
            delete next[kbId]
            return next
          })
          break
        }
        await new Promise(resolve => window.setTimeout(resolve, 900))
      }
    } catch (err) {
      if (selected?.id === connectionId && selectedKbId === kbId) {
        setError(err.message || 'Failed to track validation progress')
      }
    } finally {
      delete validationPollersRef.current[kbId]
    }
  }

  async function handleSelect(c) {
    setSelected(c)
    setYamlDraft('')
    setSaved(false)
    setValidation(null)
    setSchema(null)
    setSchemaGraph(null)
    setKnowledgeBases([])
    setSelectedKbId(null)
    setSelectorOpen(false)
    setTableSearch('')
    setError(null)
    try {
      const activeKbId = await loadKnowledgeBasesForConnection(c.id)
      const graph = await getSchemaGraph(c.id)
      setSchema(graph.schema || [])
      setSchemaGraph(graph || null)
      await loadDefinitionsForKb(c.id, activeKbId)
      const draftJob = activeKbId ? draftJobsByKb[activeKbId] : null
      if (draftJob?.jobId) pollDraftJob(draftJob.connectionId || c.id, activeKbId, draftJob.jobId)
      const validationJob = activeKbId ? validationJobsByKb[activeKbId] : null
      if (validationJob?.jobId) pollValidationJob(validationJob.connectionId || c.id, activeKbId, validationJob.jobId)
      setSelectorOpen(false)
    } catch (err) { setError(err.message) }
  }

  async function handleSelectKnowledgeBase(kbId) {
    if (!selected || !kbId) return
    setSelectedKbId(kbId)
    setError(null)
    try {
      await loadDefinitionsForKb(selected.id, kbId)
      const draftJob = draftJobsByKb[kbId]
      if (draftJob?.jobId) pollDraftJob(draftJob.connectionId || selected.id, kbId, draftJob.jobId)
      const validationJob = validationJobsByKb[kbId]
      if (validationJob?.jobId) pollValidationJob(validationJob.connectionId || selected.id, kbId, validationJob.jobId)
    } catch (err) {
      setError(err.message)
    }
  }

  function openCreateKbDialog(connectionId) {
    if (!connectionId) return
    const connection = connections.find(c => c.id === connectionId)
    setKbDialog({
      open: true,
      mode: 'create',
      connectionId,
      kbId: '',
      value: '',
      title: 'Create Knowledge Base',
      message: `Enter a name for ${(connection?.name || 'this source')}.`,
      confirmText: 'Create',
    })
  }

  function openRenameKbDialog(kbId) {
    if (!kbId || !selected) return
    const current = (knowledgeBases.find(kb => kb.id === kbId)?.name || '').trim()
    setKbDialog({
      open: true,
      mode: 'rename',
      connectionId: selected.id,
      kbId,
      value: current,
      title: 'Rename Knowledge Base',
      message: 'Update the knowledge base name.',
      confirmText: 'Save',
    })
  }

  function openDeleteKbDialog(kbId) {
    if (!kbId) return
    const current = knowledgeBases.find(kb => kb.id === kbId)
    setKbDialog({
      open: true,
      mode: 'delete',
      connectionId: selected?.id || '',
      kbId,
      value: '',
      title: 'Delete Knowledge Base',
      message: `Delete "${current?.name || 'this knowledge base'}"?`,
      confirmText: 'Delete',
    })
  }

  async function handleKbDialogConfirm() {
    if (!kbDialog.open) return
    const mode = kbDialog.mode
    const value = (kbDialog.value || '').trim()
    setError(null)
    try {
      if (mode === 'create') {
        if (!value) {
          setError('Knowledge base name is required')
          return
        }
        const connection = connections.find(c => c.id === kbDialog.connectionId)
        if (!connection) {
          setError('Connection not found')
          return
        }
        const created = await createKnowledgeBase(connection.id, value)
        if (selected?.id !== connection.id) {
          await handleSelect(connection)
        }
        const payload = await listKnowledgeBases(connection.id)
        setKnowledgeBases(payload?.items || [])
        setSelectedKbId(created.id)
        await loadDefinitionsForKb(connection.id, created.id)
        setSelectorOpen(true)
      } else if (mode === 'rename') {
        if (!selected || !kbDialog.kbId) return
        if (!value) {
          setError('Knowledge base name is required')
          return
        }
        await renameKnowledgeBase(selected.id, kbDialog.kbId, value)
        const payload = await listKnowledgeBases(selected.id)
        setKnowledgeBases(payload?.items || [])
      } else if (mode === 'delete') {
        if (!selected || !kbDialog.kbId) return
        await deleteKnowledgeBase(selected.id, kbDialog.kbId)
        const payload = await listKnowledgeBases(selected.id)
        const items = payload?.items || []
        setKnowledgeBases(items)
        const nextKbId = payload?.active_kb_id || items[0]?.id || null
        setSelectedKbId(nextKbId)
        if (nextKbId) {
          await loadDefinitionsForKb(selected.id, nextKbId)
        } else {
          setYamlDraft('')
          setValidation(null)
          setSaved(false)
        }
      }
      setKbDialog({
        open: false,
        mode: '',
        connectionId: '',
        kbId: '',
        value: '',
        title: '',
        message: '',
        confirmText: 'Save',
      })
    } catch (err) {
      setError(err.message)
    }
  }

  function _addMandatoryDescendants(seed, selectedSet, mandatoryMap) {
    const out = new Set(selectedSet)
    const queue = [...seed]
    while (queue.length > 0) {
      const current = String(queue.shift() || '').toLowerCase()
      const deps = mandatoryMap[current] || []
      for (const d of deps) {
        const dep = String(d || '').toLowerCase()
        if (!dep || out.has(dep)) continue
        out.add(dep)
        queue.push(dep)
      }
    }
    return out
  }

  function _canRemoveTable(candidate, selectedSet, mandatoryMap) {
    const c = String(candidate || '').toLowerCase()
    for (const [parent, children] of Object.entries(mandatoryMap || {})) {
      if (!selectedSet.has(parent) || parent === c) continue
      if ((children || []).map(v => String(v).toLowerCase()).includes(c)) return false
    }
    return true
  }

  async function handleGenerate() {
    setError(null)
    if (!selectedKbId) {
      setError('Select a knowledge base first.')
      return
    }
    if (!selectedTables.length) {
      setError('Select at least one table for schema generation.')
      return
    }
    setLoading(true)
    setDraftProgressByKb(prev => ({ ...prev, [selectedKbId]: null }))
    try {
      const started = await startChunkedDraftDefinitions(selected.id, {
        selected_tables: selectedTables,
        master_table: selectedMasterTable || null,
        user_description: String(kbGenerationNotes[selectedKbId] || ''),
        auto_validate: true,
        auto_save: true,
        validation_max_cases: 20,
      }, selectedKbId)
      const activeJobId = started.job_id
      if (!activeJobId) throw new Error('Failed to start generation job')
      setDraftJobsByKb(prev => ({ ...prev, [selectedKbId]: { jobId: activeJobId, connectionId: selected.id } }))
      const startedCompleted = Number(started.resumed_from_batch || 0)
      const startedTotal = Number(started.total_batches || 1)
      const startedPercent = Math.max(0, Math.min(100, Math.round((startedCompleted / Math.max(1, startedTotal)) * 100)))
      const progress = {
        status: started.status,
        message: started.resumed_from_batch > 0
          ? 'Resuming schema generation from saved progress...'
          : 'Preparing schema generation...',
        completed: startedCompleted,
        total: startedTotal,
        percent: startedPercent,
        traces: [],
      }
      setDraftProgressByKb(prev => ({ ...prev, [selectedKbId]: progress }))
      pollDraftJob(selected.id, selectedKbId, activeJobId)
    } catch (err) {
      const msg = String(err.message || '')
      setError(msg)
    }
    finally {
      setLoading(false)
    }
  }

  function toggleTable(name) {
    const id = String(name || '').toLowerCase()
    const mandatoryMap = schemaGraph?.mandatory_with_parent || {}
    setSelectedTables(prev => {
      const next = new Set((prev || []).map(v => String(v).toLowerCase()))
      if (next.has(id)) {
        if (!_canRemoveTable(id, next, mandatoryMap)) return [...next]
        next.delete(id)
        // Best-effort cleanup: remove descendants no longer required by any selected parent.
        let changed = true
        while (changed) {
          changed = false
          for (const [parent, children] of Object.entries(mandatoryMap)) {
            for (const child of children || []) {
              const c = String(child).toLowerCase()
              if (!next.has(c)) continue
              if (next.has(String(parent).toLowerCase())) continue
              if (_canRemoveTable(c, next, mandatoryMap)) {
                next.delete(c)
                changed = true
              }
            }
          }
        }
        const nextList = [...next]
        if (selectedKbId && !next.has(selectedMasterTable)) {
          setMasterTableByKb(prevMaster => ({ ...prevMaster, [selectedKbId]: '' }))
        }
        return nextList
      }
      next.add(id)
      return [..._addMandatoryDescendants([id], next, mandatoryMap)]
    })
  }

  async function handleApplyTableSelection() {
    if (!selected || !selectedKbId) {
      setSelectorOpen(false)
      return
    }
    setError(null)
    try {
      const appliedMaster = selectedTables.includes(selectedMasterTable) ? selectedMasterTable : null
      const updated = await updateKnowledgeBaseSelectedTables(selected.id, selectedKbId, selectedTables, appliedMaster)
      setKnowledgeBases(prev => (prev || []).map(kb => (
        kb.id === selectedKbId
          ? { ...kb, selected_tables: [...selectedTables], master_table: String(updated?.master_table || '') || null }
          : kb
      )))
      setMasterTableByKb(prev => ({ ...prev, [selectedKbId]: String(updated?.master_table || '').toLowerCase() }))
    } catch (err) {
      setError(err.message)
      return
    }
    setSelectorOpen(false)
  }

  async function runValidation(yamlText = yamlDraft) {
    if (!selected || !yamlText) return
    if (!selectedKbId) {
      setError('Select a knowledge base first.')
      return
    }
    setError(null)
    setValidating(true)
    setValidation(null)
    setValidationProgressByKb(prev => ({
      ...prev,
      [selectedKbId]: { percent: 2, message: 'Starting validation...', elapsedSec: 0, total: 0, passed: 0, failed: 0, autoFixedCases: 0, round: 1, totalRounds: 1, currentCaseName: null },
    }))
    try {
      const started = await startValidationDefinitions(selected.id, yamlText, 20, selectedKbId)
      const jobId = started?.job_id
      if (!jobId) throw new Error('Failed to start validation job')
      setValidationJobsByKb(prev => ({ ...prev, [selectedKbId]: { jobId, connectionId: selected.id } }))
      pollValidationJob(selected.id, selectedKbId, jobId)
    } catch (err) {
      setError(err.message)
      setValidation(null)
    }
  }

  async function handleSave() {
    setError(null)
    setLoading(true)
    try {
      await saveDefinitions(selected.id, yamlDraft, selectedKbId)
      setSaved(true)
    } catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }

  return (
    <div className="page kb-page">
      <div className="page-header">
        <div>
          <h1>Knowledge Base</h1>
          <p className="muted">Create and manage friendly knowledge bases for each data source.</p>
        </div>
      </div>

      {error && <div className="inline-error">{error}</div>}

      <div className={`kb-layout ${sidebarCollapsed ? 'collapsed' : ''}`}>
        <div className="kb-sidebar">
          <div className={`dashboard-sidebar-head ${sidebarCollapsed ? 'collapsed' : ''}`}>
            {!sidebarCollapsed && <h3>Data Sources</h3>}
            <button
              type="button"
              className="dashboard-collapse-btn"
              onClick={() => setSidebarCollapsed(v => !v)}
              title={sidebarCollapsed ? 'Expand sources' : 'Collapse sources'}
            >
              {sidebarCollapsed ? '›' : '‹'}
            </button>
          </div>
          {!sidebarCollapsed && (
            <>
              {connections.length === 0 && <p className="empty">No connections yet.</p>}
              {connections.map(c => (
                <div key={c.id} className={`kb-source-row ${selected?.id === c.id ? 'active' : ''}`}>
                  <button
                    className={`kb-source ${selected?.id === c.id ? 'active' : ''}`}
                    onClick={() => handleSelect(c)}
                  >
                    <span className="conn-type-badge small">{c.type}</span>
                    <span>{c.name || (c.type === 'csv' ? (c.config?.filename || 'CSV') : (c.config?.project || c.type))}</span>
                    {c.has_definitions && <span className="dot-ok" />}
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    title="Create knowledge base"
                    onClick={() => openCreateKbDialog(c.id)}
                  >
                    +
                  </button>
                </div>
              ))}
            </>
          )}
        </div>

        <div className="kb-main">
          {!selected && <p className="empty">Select a data source to view or edit its definitions.</p>}

          {selected && (
            <>
              <div className="schema-preview">
                <div className="kb-section-head">
                  <h3>Knowledge Bases</h3>
                  <div className="header-actions">
                    <button
                      type="button"
                      className="dashboard-collapse-btn"
                      onClick={() => setKbListCollapsed(v => !v)}
                      title={kbListCollapsed ? 'Expand knowledge bases' : 'Collapse knowledge bases'}
                    >
                      {kbListCollapsed ? '▾' : '▴'}
                    </button>
                  </div>
                </div>
                {!kbListCollapsed && (
                  <>
                    <div className="table-picker-actions">
                      <span className="muted">Create multiple views for the same source.</span>
                      <div className="header-actions">
                        <button type="button" className="icon-btn" title="Create knowledge base" onClick={() => openCreateKbDialog(selected?.id)}>
                          +
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          title="Rename active knowledge base"
                          onClick={() => openRenameKbDialog(selectedKbId)}
                          disabled={!selectedKbId}
                        >
                          ✎
                        </button>
                      </div>
                    </div>
                    <div className="kb-list">
                      {(knowledgeBases || []).map(kb => (
                        <div key={kb.id} className={`kb-item ${selectedKbId === kb.id ? 'active' : ''}`}>
                          <button
                            type="button"
                            className="kb-item-main"
                            onClick={() => handleSelectKnowledgeBase(kb.id)}
                          >
                            <span>{kb.name}</span>
                            {kb.has_definitions && <span className="dot-ok" />}
                          </button>
                          <div className="kb-item-actions">
                            <button
                              type="button"
                              className="icon-btn"
                              title="Rename knowledge base"
                              onClick={() => openRenameKbDialog(kb.id)}
                            >
                              ✎
                            </button>
                            <button
                              type="button"
                              className="icon-btn danger"
                              title="Delete knowledge base"
                              onClick={() => openDeleteKbDialog(kb.id)}
                            >
                              🗑
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}
              </div>

              {schema?.length > 0 && (
                <div className="schema-preview">
                  <div className="kb-section-head">
                    <h3>Schema Selection</h3>
                    <div className="header-actions">
                      <button
                        type="button"
                        className="dashboard-collapse-btn"
                        onClick={() => setSchemaPanelCollapsed(v => !v)}
                        title={schemaPanelCollapsed ? 'Expand schema section' : 'Collapse schema section'}
                      >
                        {schemaPanelCollapsed ? '▾' : '▴'}
                      </button>
                    </div>
                  </div>
                  {!schemaPanelCollapsed && (
                    <div className="table-picker-actions">
                      <span className="muted">
                        Selected {selectedTables.length}/{schema.length} tables
                        {selectedMasterTable ? ` • Master: ${selectedMasterTable}` : ''}
                      </span>
                      <div className="header-actions">
                        <button type="button" className="btn-secondary" onClick={() => setSelectorOpen(true)}>
                          Open Table Selector
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {selectorOpen && (
                <div className="schema-modal-overlay">
                  <div className="schema-modal">
                    <div className="schema-modal-header">
                      <h3>Select Tables</h3>
                      <div className="header-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => setSelectedTables((schemaGraph?.nodes || []).map(n => String(n.id || '').toLowerCase()))}
                        >
                          Select all
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => {
                            setSelectedTables([])
                            if (selectedKbId) {
                              setMasterTableByKb(prev => ({ ...prev, [selectedKbId]: '' }))
                            }
                          }}
                        >
                          Clear
                        </button>
                        <button type="button" className="btn-primary-sm" onClick={handleApplyTableSelection}>
                          Apply Selection
                        </button>
                      </div>
                    </div>
                    <p className="muted">Required child tables auto-select with parents.</p>
                    <div className="table-picker-actions">
                      <span className="muted">Master table runs first and acts as the reference anchor.</span>
                      <div className="header-actions">
                        <select
                          className="kb-master-select"
                          value={selectedMasterTable}
                          onChange={e => setMasterTableByKb(prev => ({ ...prev, [selectedKbId]: e.target.value }))}
                        >
                          <option value="">No master table</option>
                          {selectedTables
                            .map(id => {
                              const node = (schemaGraph?.nodes || []).find(n => String(n.id).toLowerCase() === String(id).toLowerCase())
                              return { id: String(id).toLowerCase(), label: node?.label || id }
                            })
                            .sort((a, b) => a.label.localeCompare(b.label))
                            .map(item => (
                              <option key={item.id} value={item.id}>
                                {item.label}
                              </option>
                            ))}
                        </select>
                      </div>
                    </div>
                    <div className="kb-search-row">
                      <input
                        type="text"
                        className="kb-search-input"
                        placeholder="Search tables..."
                        value={tableSearch}
                        onChange={e => setTableSearch(e.target.value)}
                      />
                    </div>
                    <div className="schema-flow-grid">
                      {(schemaGraph?.groups || []).map(group => {
                        const tables = (group.tables || []).filter(tableId => {
                          const node = (schemaGraph?.nodes || []).find(n => String(n.id).toLowerCase() === String(tableId).toLowerCase())
                          const label = String(node?.label || tableId).toLowerCase()
                          const query = String(tableSearch || '').trim().toLowerCase()
                          if (!query) return true
                          return label.includes(query) || String(tableId).toLowerCase().includes(query)
                        })
                        if (!tables.length) return null
                        return (
                          <div key={group.id} className="schema-flow-group">
                            <div className="schema-flow-title">{group.name}</div>
                            {tables.map(tableId => {
                              const requiredChildren = (schemaGraph?.mandatory_with_parent?.[tableId] || [])
                                .map(v => String(v).toLowerCase())
                              const selectedSet = new Set(selectedTables.map(v => String(v).toLowerCase()))
                              const requiredBySelectedParent = Object.entries(schemaGraph?.mandatory_with_parent || {})
                                .some(([parent, children]) => selectedSet.has(String(parent).toLowerCase()) && (children || []).map(v => String(v).toLowerCase()).includes(String(tableId).toLowerCase()))
                              const checked = selectedSet.has(String(tableId).toLowerCase())
                              const node = (schemaGraph?.nodes || []).find(n => String(n.id).toLowerCase() === String(tableId).toLowerCase())
                              return (
                                <label key={tableId} className={`schema-flow-node ${checked ? 'active' : ''}`}>
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    disabled={requiredBySelectedParent}
                                    onChange={() => toggleTable(tableId)}
                                  />
                                  <span>{node?.label || tableId}</span>
                                  {requiredChildren.length > 0 && <small>requires {requiredChildren.length}</small>}
                                </label>
                              )
                            })}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                </div>
              )}

              <div className="kb-actions-block">
                <label className="kb-instruction-block">
                  <span>Optional generation instructions</span>
                  <textarea
                    className="kb-instruction-input"
                    value={String(kbGenerationNotes[selectedKbId] || '')}
                    onChange={e => setKbGenerationNotes(prev => ({ ...prev, [selectedKbId]: e.target.value }))}
                    placeholder="e.g. Treat status as lifecycle stages, prefer financial metrics in USD, prioritize invoice + payment joins."
                    rows={3}
                  />
                </label>
                <div className="form-actions kb-primary-actions">
                  <button className="btn-secondary" onClick={handleGenerate} disabled={loading}>
                    {loading ? 'Generating…' : yamlDraft ? 'Regenerate' : 'Generate Definitions'}
                  </button>
                </div>

                {draftProgress && (
                  <div className="draft-progress">
                    <div className="draft-progress-row">
                      <strong>{draftProgress.percent ?? 0}%</strong>
                      <span>{draftProgress.message || 'Generating semantic layer...'}</span>
                    </div>
                    <div className="draft-progress-bar">
                      <div className="draft-progress-fill" style={{ width: `${draftProgress.percent ?? 0}%` }} />
                    </div>
                  </div>
                )}
              </div>

              {yamlDraft && (
                <>
                  <label className="kb-yaml-block">
                    <span>Definitions (YAML) {saved && <span className="saved-tag">Saved</span>}</span>
                    <textarea
                      className="yaml-editor"
                      value={yamlDraft}
                      onChange={e => {
                        setYamlDraft(e.target.value)
                        setSaved(false)
                        setValidation(null)
                      }}
                      rows={18}
                      spellCheck={false}
                    />
                  </label>
                  <div className="form-actions">
                    <button
                      className="btn-primary-sm"
                      onClick={handleSave}
                      disabled={loading || saved || !yamlDraft.trim()}
                    >
                      {saved ? 'Saved' : loading ? 'Saving…' : 'Save Definitions'}
                    </button>
                    <button
                      className="btn-secondary"
                      onClick={() => runValidation()}
                      disabled={loading || isValidationRunning}
                    >
                      {isValidationRunning ? 'Running Validation…' : 'Run Validation Suite'}
                    </button>
                  </div>

                  {(isValidationRunning || validation) && (
                    <div className="validation-panel">
                      <div className="validation-header">
                        <h3>Validation Results</h3>
                        {(validation || (isValidationRunning && validationLiveTotals)) && (
                          <div className="validation-summary">
                            <span className="summary-chip ok">PASS {(isValidationRunning && validationLiveTotals ? validationLiveTotals : validationTotals).passed}</span>
                            <span className="summary-chip bad">FAIL {(isValidationRunning && validationLiveTotals ? validationLiveTotals : validationTotals).failed}</span>
                            <span className="summary-chip">TOTAL {(isValidationRunning && validationLiveTotals ? validationLiveTotals : validationTotals).total}</span>
                            <span className="summary-chip info">AUTO-FIXED {(isValidationRunning && validationLiveTotals ? validationLiveTotals : validationTotals).autoFixedCases}</span>
                            <span className="summary-chip info">SCHEMA REPAIRS {(isValidationRunning && validationLiveTotals ? validationLiveTotals : validationTotals).schemaRepairRounds}</span>
                          </div>
                        )}
                      </div>
                      {validation?.auto_repair_applied && (
                        <p className="muted">
                          Auto-repair updated the draft schema in {validation.auto_repair_rounds} round(s) based on failed cases.
                        </p>
                      )}

                      {isValidationRunning && validationProgress && (
                        <div className="validation-progress">
                          <div className="draft-progress-row">
                            <strong>{validationProgress.percent}%</strong>
                            <span>
                              {validationProgress.currentCaseName
                                ? `Running: ${validationProgress.currentCaseName}`
                                : validationProgress.message}
                            </span>
                          </div>
                          <div className="draft-progress-bar">
                            <div className="draft-progress-fill" style={{ width: `${validationProgress.percent}%` }} />
                          </div>
                        </div>
                      )}

                      {validation && (
                        <p className="muted">
                          Validation finished with {validationTotals.passed} pass, {validationTotals.failed} fail,{' '}
                          {validationTotals.autoFixedCases} auto-fixed case(s), and {validationTotals.schemaRepairRounds} schema repair round(s).
                        </p>
                      )}
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </div>
      </div>

      {kbDialog.open && (
        <div className="dashboard-modal-overlay">
          <div className="dashboard-modal kb-dialog">
            <h3>{kbDialog.title}</h3>
            <p className="muted kb-dialog-msg">{kbDialog.message}</p>
            {kbDialog.mode !== 'delete' && (
              <label>
                <span>Name</span>
                <input
                  type="text"
                  value={kbDialog.value}
                  onChange={e => setKbDialog(prev => ({ ...prev, value: e.target.value }))}
                  placeholder="Enter name"
                  autoFocus
                />
              </label>
            )}
            <div className="form-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setKbDialog(prev => ({ ...prev, open: false }))}
              >
                Cancel
              </button>
              <button
                type="button"
                className={`btn-primary-sm ${kbDialog.mode === 'delete' ? 'danger' : ''}`}
                onClick={handleKbDialogConfirm}
              >
                {kbDialog.confirmText}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
