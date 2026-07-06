const API = '/api';

function withKb(url, kbId = null) {
  if (!kbId) return url;
  const qs = new URLSearchParams({ kb_id: kbId });
  return `${url}?${qs.toString()}`;
}

// ---------------------------------------------------------------------------
// Connections
// ---------------------------------------------------------------------------
export async function createConnection(type, config, name = null, enumReference = null) {
  const res = await fetch(`${API}/connections`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, config, name, enum_reference: enumReference }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function testConnection(type, config) {
  const res = await fetch(`${API}/connections/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, config }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function uploadCsv(file) {
  const form = new FormData();
  form.append('file', file);
  const res = await fetch(`${API}/connections/upload-csv`, { method: 'POST', body: form });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function listConnections() {
  const res = await fetch(`${API}/connections`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function deleteConnection(id) {
  const res = await fetch(`${API}/connections/${id}`, { method: 'DELETE' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function updateConnection(id, payloadOrName) {
  const payload = (payloadOrName && typeof payloadOrName === 'object')
    ? payloadOrName
    : { name: payloadOrName };
  const res = await fetch(`${API}/connections/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

// ---------------------------------------------------------------------------
// Schema & Definitions
// ---------------------------------------------------------------------------
export async function getSchema(connectionId) {
  const res = await fetch(`${API}/connections/${connectionId}/schema`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function getSchemaGraph(connectionId) {
  const res = await fetch(`${API}/connections/${connectionId}/schema/graph`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function listKnowledgeBases(connectionId) {
  const res = await fetch(`${API}/connections/${connectionId}/knowledge-bases`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function listAllKnowledgeBases() {
  const res = await fetch(`${API}/knowledge-bases`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function createKnowledgeBase(connectionId, name) {
  const res = await fetch(`${API}/connections/${connectionId}/knowledge-bases`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function renameKnowledgeBase(connectionId, kbId, name) {
  const res = await fetch(`${API}/connections/${connectionId}/knowledge-bases/${kbId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function deleteKnowledgeBase(connectionId, kbId) {
  const res = await fetch(`${API}/connections/${connectionId}/knowledge-bases/${kbId}`, {
    method: 'DELETE',
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function updateKnowledgeBaseSelectedTables(connectionId, kbId, selectedTables, masterTable = null) {
  const res = await fetch(`${API}/connections/${connectionId}/knowledge-bases/${kbId}/selected-tables`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ selected_tables: selectedTables, master_table: masterTable }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function draftDefinitions(connectionId, userDescription = null, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions/draft`, kbId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ user_description: userDescription || null }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function startChunkedDraftDefinitions(connectionId, payload, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions/draft-chunked/start`, kbId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function getChunkedDraftStatus(connectionId, jobId) {
  const res = await fetch(`${API}/connections/${connectionId}/definitions/draft-chunked/${jobId}`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function saveDefinitions(connectionId, yaml, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions`, kbId), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ yaml }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function getDefinitions(connectionId, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions`, kbId));
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function validateDefinitions(connectionId, yaml = null, maxCases = 12, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions/validate`, kbId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ yaml: yaml || null, max_cases: maxCases }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function startValidationDefinitions(connectionId, yaml = null, maxCases = 12, kbId = null) {
  const res = await fetch(withKb(`${API}/connections/${connectionId}/definitions/validate/start`, kbId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ yaml: yaml || null, max_cases: maxCases }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function getValidationDefinitionsStatus(connectionId, jobId) {
  const res = await fetch(`${API}/connections/${connectionId}/definitions/validate/${jobId}`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

// ---------------------------------------------------------------------------
// Ask
// ---------------------------------------------------------------------------
export async function askQuestion(connectionId, question) {
  const res = await fetch(`${API}/connections/${connectionId}/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function askQuestionByKnowledgeBase(kbId, question) {
  const res = await fetch(`${API}/knowledge-bases/${kbId}/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function forceResolveEnumsByKnowledgeBase(kbId, payload) {
  const res = await fetch(`${API}/knowledge-bases/${kbId}/enum/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload || {}),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function addKnowledgeBaseFeedback(kbId, suggestion) {
  const res = await fetch(`${API}/knowledge-bases/${kbId}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ suggestion }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

// ---------------------------------------------------------------------------
// Dashboards
// ---------------------------------------------------------------------------
export async function listDashboards() {
  const res = await fetch(`${API}/dashboards`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function createDashboard(name, description = '', chartTheme = 'mono') {
  const res = await fetch(`${API}/dashboards`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, description, chart_theme: chartTheme }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function updateDashboard(id, payload) {
  const res = await fetch(`${API}/dashboards/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function deleteDashboard(id) {
  const res = await fetch(`${API}/dashboards/${id}`, { method: 'DELETE' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function addDashboardWidget(dashboardId, payload) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/widgets`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function deleteDashboardWidget(dashboardId, widgetId) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/widgets/${widgetId}`, { method: 'DELETE' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function refreshDashboard(dashboardId) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/refresh`, { method: 'POST' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function refreshDashboardWidget(dashboardId, widgetId) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/widgets/${widgetId}/refresh`, { method: 'POST' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function reorderDashboardWidgets(dashboardId, widgetIds) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/widgets/reorder`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ widget_ids: widgetIds }),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function updateDashboardWidget(dashboardId, widgetId, payload) {
  const res = await fetch(`${API}/dashboards/${dashboardId}/widgets/${widgetId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

// ---------------------------------------------------------------------------
// History
// ---------------------------------------------------------------------------
export async function getHistory() {
  const res = await fetch(`${API}/history`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function clearHistory() {
  const res = await fetch(`${API}/history`, { method: 'DELETE' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function deleteHistoryItem(id) {
  const res = await fetch(`${API}/history/${id}`, { method: 'DELETE' });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

// ---------------------------------------------------------------------------
// Profile
// ---------------------------------------------------------------------------
export async function getProfile() {
  const res = await fetch(`${API}/profile`);
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}

export async function updateProfile(data) {
  const res = await fetch(`${API}/profile`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
  return res.json();
}
