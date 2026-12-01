// first: the app's one-time handoff is written before any module reads storage
import './originMove'
// next: telemetry takes this load's automation mark before any route rewrites the address
import './telemetry'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { aliasInviteLink } from './codes'
import { NearbyDebugMount } from './nearbyGate'
import { loadLanguage } from './i18n'
import { loadOwnLook } from './companion/own'
import { startReviewSessions } from './reviewPrompt'

// an older ?room= or ?party= invite reads as ?code= before anything looks at the address
aliasInviteLink()

// in the app, this launch or page load is a moment of use for the rating ask
startReviewSessions()

function render() {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
      <NearbyDebugMount />
    </StrictMode>,
  )
}

// in the app, the language chosen and the account's look kept on either
// launch path (hosted or the bundled offline page) are read from the native
// store before anything draws
const native = [loadLanguage(), loadOwnLook()].filter((p) => p !== null)
if (native.length) void Promise.all(native).finally(render)
else render()
