import { useNavigate } from 'react-router-dom'
import './Landing.css'

export default function Landing() {
  const navigate = useNavigate()

  return (
    <div className="landing">
      {/* Nav */}
      <nav className="landing-nav">
        <span className="landing-brand">Data<span className="hl">Plumber</span></span>
        <button className="btn-ghost" onClick={() => navigate('/login')}>Login</button>
      </nav>

      {/* Hero */}
      <section className="hero">
        <span className="hero-badge">Agentic Analytics</span>
        <h1>Ask your data anything.<br />Get <span className="hl">metrics</span> &amp; <span className="hl">deep-dive analysis</span>.</h1>
        <p className="hero-sub">
          Connect your PostgreSQL, BigQuery, or upload a CSV. Describe your schema in plain language.
          Then ask business questions and get instant answers with charts, tables, and narrative insights.
        </p>
        <div className="hero-actions">
          <button className="btn-primary" onClick={() => navigate('/login')}>Login</button>
          <button className="btn-outline" onClick={() => document.getElementById('how')?.scrollIntoView({ behavior: 'smooth' })}>See How It Works</button>
        </div>
      </section>

      {/* How it works */}
      <section className="how" id="how">
        <h2>How it works</h2>
        <div className="how-grid">
          <div className="how-card">
            <span className="how-num">1</span>
            <h3>Connect</h3>
            <p>Bring your own Postgres, BigQuery, or upload a CSV. Your data stays yours — we never store it.</p>
          </div>
          <div className="how-card">
            <span className="how-num">2</span>
            <h3>Define</h3>
            <p>Describe your tables in plain language. Our AI drafts a semantic layer — you review and confirm.</p>
          </div>
          <div className="how-card">
            <span className="how-num">3</span>
            <h3>Ask</h3>
            <p>Ask questions like "Why did revenue drop last month?" and get metrics, charts, and analysis.</p>
          </div>
        </div>
      </section>

      {/* Features */}
      <section className="features">
        <div className="feature-row">
          <div className="feature-text">
            <h3>Natural Language Definitions</h3>
            <p>No more guessing what <code>col_x_23</code> means. Tell the AI what each column represents in plain English and it remembers forever.</p>
          </div>
          <div className="feature-visual placeholder-vis">
            <span>Knowledge Base</span>
          </div>
        </div>
        <div className="feature-row reverse">
          <div className="feature-text">
            <h3>Instant Charts &amp; Analysis</h3>
            <p>Every answer comes with auto-generated visualizations and a concise narrative — so you understand the "why" behind the numbers.</p>
          </div>
          <div className="feature-visual placeholder-vis">
            <span>Charts &amp; Insights</span>
          </div>
        </div>
        <div className="feature-row">
          <div className="feature-text">
            <h3>Bring Any Data Source</h3>
            <p>PostgreSQL, Google BigQuery, or plain CSV files — connect in seconds and start asking questions immediately.</p>
          </div>
          <div className="feature-visual placeholder-vis">
            <span>Connectors</span>
          </div>
        </div>
      </section>

      {/* CTA */}
      <section className="cta-section">
        <h2>Ready to talk to your data?</h2>
        <p>Open login and start querying your data.</p>
        <button className="btn-primary" onClick={() => navigate('/login')}>Login</button>
      </section>

      {/* Footer */}
      <footer className="landing-footer">
        <span className="landing-brand-sm">Data<span className="hl">Plumber</span></span>
        <span className="footer-muted">Agentic analytics for modern teams</span>
      </footer>
    </div>
  )
}
