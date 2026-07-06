import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import Landing from './pages/Landing'
import Login from './pages/Login'
import Layout from './components/Layout'
import Ask from './pages/Ask'
import Dashboards from './pages/Dashboards'
import Connections from './pages/Connections'
import KnowledgeBase from './pages/KnowledgeBase'
import History from './pages/History'
import Settings from './pages/Settings'

const AUTH_KEY = 'data_plumber_auth'

function isAuthenticated() {
  try {
    return localStorage.getItem(AUTH_KEY) === '1'
  } catch {
    return false
  }
}

function RequireAuth({ children }) {
  const location = useLocation()
  if (!isAuthenticated()) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />
  }
  return children
}

function LoginRoute() {
  const navigate = useNavigate()
  if (isAuthenticated()) {
    return <Navigate to="/app" replace />
  }
  return (
    <Login
      onLoginSuccess={() => {
        navigate('/app', { replace: true })
      }}
      authKey={AUTH_KEY}
    />
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/landing" element={<Navigate to="/" replace />} />
        <Route path="/login" element={<LoginRoute />} />
        <Route
          path="/app"
          element={(
            <RequireAuth>
              <Layout authKey={AUTH_KEY} />
            </RequireAuth>
          )}
        >
          <Route index element={<Ask />} />
          <Route path="dashboards" element={<Dashboards />} />
          <Route path="connections" element={<Connections />} />
          <Route path="knowledge" element={<KnowledgeBase />} />
          <Route path="history" element={<History />} />
          <Route path="settings" element={<Settings />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
