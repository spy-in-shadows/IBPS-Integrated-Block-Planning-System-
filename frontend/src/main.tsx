import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App.tsx'
import { AuthProvider } from './auth/AuthProvider'
import { ServerWarmup } from './components/ServerWarmup'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      {/* Hold the app until the API answers /api/health (the free Render instance may be asleep). */}
      <ServerWarmup>
        <AuthProvider>
          <App />
        </AuthProvider>
      </ServerWarmup>
    </BrowserRouter>
  </StrictMode>,
)
