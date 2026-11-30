import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import OperatorLogin from './components/OperatorLogin.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <OperatorLogin />
  </StrictMode>,
)
