import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import '@fontsource/manrope/cyrillic-400.css'
import '@fontsource/manrope/cyrillic-500.css'
import '@fontsource/manrope/cyrillic-600.css'
import '@fontsource/manrope/latin-400.css'
import '@fontsource/forum/cyrillic-400.css'
import '@fontsource/forum/latin-400.css'
import App from './App'
import { ApiProvider } from './state/ApiProvider'
import './theme.css'
import './styles.css'
import './polish.css'
import { PhotoViewerProvider } from './components/PhotoViewer'
import { PhotoVerificationPrompts } from './components/PhotoVerificationPrompts'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter><ApiProvider><PhotoViewerProvider><PhotoVerificationPrompts><App /></PhotoVerificationPrompts></PhotoViewerProvider></ApiProvider></BrowserRouter>
  </React.StrictMode>,
)
