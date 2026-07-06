import { useEffect, useState } from 'react'
import { NavLink, Outlet, useNavigate, useLocation } from 'react-router-dom'
import './Layout.css'

const NAV_ITEMS = [
  { to: '/app', icon: 'ask', label: 'Ask', end: true },
  { to: '/app/dashboards', icon: 'dashboards', label: 'Dashboards' },
  { to: '/app/connections', icon: 'databases', label: 'Databases' },
  { to: '/app/knowledge', icon: 'knowledge', label: 'Knowledge Base' },
  { to: '/app/history', icon: 'history', label: 'History' },
  { to: '/app/settings', icon: 'settings', label: 'Settings' },
]

function NavIcon({ name }) {
  const common = {
    fill: 'none',
    viewBox: '0 0 24 24',
    stroke: 'currentColor',
    strokeWidth: '1.9',
    strokeLinecap: 'round',
    strokeLinejoin: 'round',
    'aria-hidden': true,
  }
  switch (name) {
    case 'ask':
      return (
        <svg {...common}>
          <path d="M13 2 4 14h7l-1 8 10-14h-7z" />
        </svg>
      )
    case 'dashboards':
      return (
        <svg {...common}>
          <rect x="3" y="3" width="18" height="18" rx="2" />
          <path d="M7 14V9M12 14V6M17 14v-3" />
        </svg>
      )
    case 'databases':
      return (
        <svg {...common}>
          <ellipse cx="12" cy="5" rx="7" ry="3" />
          <path d="M5 5v6c0 1.7 3.1 3 7 3s7-1.3 7-3V5M5 11v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" />
        </svg>
      )
    case 'knowledge':
      return (
        <svg {...common}>
          <path d="M3 5a2 2 0 0 1 2-2h6v18H5a2 2 0 0 0-2 2z" />
          <path d="M21 5a2 2 0 0 0-2-2h-6v18h6a2 2 0 0 1 2 2z" />
        </svg>
      )
    case 'history':
      return (
        <svg {...common}>
          <path d="M3 12a9 9 0 1 0 3-6.7" />
          <path d="M3 3v5h5M12 7v6l4 2" />
        </svg>
      )
    case 'settings':
      return (
        <svg {...common}>
          <path d="M12 15.5A3.5 3.5 0 1 0 12 8.5a3.5 3.5 0 0 0 0 7z" />
          <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.88-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1-1.55 1.7 1.7 0 0 0-1.88.34l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.55-1A1.7 1.7 0 0 0 4.3 7.12l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.88-.34l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.7 1.7 0 0 0 19.4 9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1z" />
        </svg>
      )
    case 'home':
      return (
        <svg {...common}>
          <path d="m3 11 9-8 9 8" />
          <path d="M5 10v10h14V10" />
        </svg>
      )
    default:
      return null
  }
}

export default function Layout({ authKey = 'data_plumber_auth' }) {
  const navigate = useNavigate()
  const location = useLocation()
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem('data_plumber_nav_collapsed') === '1'
    } catch {
      return false
    }
  })
  const isWideRoute = (
    location.pathname.startsWith('/app/dashboards')
    || location.pathname.startsWith('/app/knowledge')
  )

  useEffect(() => {
    try {
      localStorage.setItem('data_plumber_nav_collapsed', collapsed ? '1' : '0')
    } catch {}
  }, [collapsed])

  return (
    <div className="layout">
      <aside className={`sidebar ${collapsed ? 'collapsed' : ''}`}>
        <div className="sidebar-header" onClick={() => navigate('/app')} role="button" tabIndex={0}>
          <span className="sidebar-brand">Data<span className="hl">Plumber</span></span>
          <button
            type="button"
            className="sidebar-toggle"
            onClick={e => {
              e.stopPropagation()
              setCollapsed(v => !v)
            }}
            title={collapsed ? 'Expand navigation' : 'Collapse navigation'}
            aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
          >
            {collapsed ? '»' : '«'}
          </button>
        </div>

        <nav className="sidebar-nav">
          {NAV_ITEMS.map(item => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
            >
              <span className="nav-icon"><NavIcon name={item.icon} /></span>
              <span className="nav-label">{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <button className="nav-item back-btn" onClick={() => navigate('/')}>
            <span className="nav-icon"><NavIcon name="home" /></span>
            <span className="nav-label">Home</span>
          </button>
          <button
            className="nav-item back-btn"
            onClick={() => {
              try {
                localStorage.removeItem(authKey)
              } catch {}
              navigate('/login')
            }}
          >
            <span className="nav-icon">⎋</span>
            <span className="nav-label">Logout</span>
          </button>
        </div>
      </aside>

      <main className={`content ${isWideRoute ? 'content-wide' : ''} ${collapsed ? 'content-collapsed' : ''}`}>
        <Outlet />
      </main>
    </div>
  )
}
