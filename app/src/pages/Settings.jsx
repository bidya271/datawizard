import { useEffect, useState } from 'react'
import { getProfile, updateProfile } from '../api'
import './Pages.css'

export default function Settings() {
  const [profile, setProfile] = useState({ name: '', role: '', company: '', email: '' })
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    (async () => {
      try { setProfile(await getProfile()) } catch {}
    })()
  }, [])

  async function handleSave(e) {
    e.preventDefault()
    setSaving(true)
    setSaved(false)
    try {
      await updateProfile(profile)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch {}
    finally { setSaving(false) }
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Settings</h1>
          <p className="muted">Your profile and preferences.</p>
        </div>
      </div>

      <div className="settings-card">
        <h3>Profile</h3>
        <form onSubmit={handleSave}>
          <label>
            <span>Name</span>
            <input type="text" placeholder="Your name" value={profile.name} onChange={e => setProfile(p => ({ ...p, name: e.target.value }))} />
          </label>
          <label>
            <span>Role</span>
            <input type="text" placeholder="e.g. Data Analyst, VP Finance" value={profile.role} onChange={e => setProfile(p => ({ ...p, role: e.target.value }))} />
          </label>
          <label>
            <span>Company</span>
            <input type="text" placeholder="Your company" value={profile.company} onChange={e => setProfile(p => ({ ...p, company: e.target.value }))} />
          </label>
          <label>
            <span>Email</span>
            <input type="email" placeholder="you@company.com" value={profile.email} onChange={e => setProfile(p => ({ ...p, email: e.target.value }))} />
          </label>
          <div className="form-actions">
            <button type="submit" className="btn-primary-sm" disabled={saving}>
              {saving ? 'Saving…' : saved ? 'Saved!' : 'Save Profile'}
            </button>
          </div>
        </form>
      </div>

      <div className="settings-card">
        <h3>About</h3>
        <p className="muted">
          <strong>Data Plumber</strong> — Agentic analytics.<br />
          Connect your data, define it in plain language, and ask anything.
        </p>
      </div>
    </div>
  )
}
