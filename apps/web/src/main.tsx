import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { CustomerChatPage } from './pages/CustomerChatPage'
import { OwnerDashboardPage } from './pages/OwnerDashboardPage'

const rootElement = document.getElementById('root')
if (!rootElement) throw new Error('The application root element is missing.')

const path = window.location.pathname.replace(/\/+$/u, '') || '/'
const page = path === '/order'
  ? <CustomerChatPage />
  : path === '/dashboard'
    ? <OwnerDashboardPage />
    : <App />

createRoot(rootElement).render(
  <StrictMode>
    {page}
  </StrictMode>,
)
