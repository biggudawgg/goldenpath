import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ToastProvider } from '@/components/ui/toast'
import './index.css'
import App from './App.tsx'

// offline support (public/sw.js); production only, so the dev server's hot reload is never served from a cache
if (import.meta.env.PROD && 'serviceWorker' in navigator) void navigator.serviceWorker.register('/sw.js').catch(() => {})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ToastProvider position="top-center">
      <App />
    </ToastProvider>
  </StrictMode>,
)
