// first: the app's one-time handoff is written before any module reads storage
import './originMove'
// next: telemetry takes this load's automation mark before any route rewrites the address
import './telemetry'
import { StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { LadderGame } from './watch/LadderRoute'
import { isNative } from './native'
import { aliasInviteLink } from './codes'
import { NearbyDebugMount } from './nearbyGate'
import { loadLanguage } from './i18n'
import { loadOwnLook } from './companion/own'
import { loadOwnBoard } from './boards/own'
import { loadBoardSounds } from './boards/sounds/access'
import { startReviewSessions } from './reviewPrompt'

// an older ?room= or ?party= invite reads as ?code= before anything looks at the address
aliasInviteLink()

// in the app, this launch or page load is a moment of use for the rating ask
startReviewSessions()

const ladder = /^\/ladder\/games\/(g_[0-9a-f]{16})(?:\/([1-9][0-9]{0,8}))?$/.exec(location.pathname)

function render() {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      {ladder && !isNative() ? (
        <Suspense fallback={null}><LadderGame game={ladder[1]} initial={Number(ladder[2] ?? 0)} /></Suspense>
      ) : <><App /><NearbyDebugMount /></>}
    </StrictMode>,
  )
}

// in the app, the language chosen and the account's look, board and sounds kept on either
// launch path (hosted or the bundled offline page) are read from the native
// store before anything draws
const native = [loadLanguage(), loadOwnLook(), loadOwnBoard(), loadBoardSounds()].filter((p) => p !== null)
if (native.length) void Promise.all(native).finally(render)
else render()
