# Phase 4 – Step 1: Voice control + UI polish (frontend only)

NEW file
- frontend/src/hooks/useVoice.js            (mic + speech helpers, Web Speech API, no packages)
UPDATED file (back up first)
- frontend/src/pages/AIAgentChat.jsx        (mic button, voice reply toggle, quick chips, thinking indicator)
NOT touched: backend, api.js, openai_service.py, memory drawer logic, approval cards, Sidebar.jsx.
No npm install needed. No new packages. No cost.

## 1. Back up, copy
    cd NEXUS-AI\frontend
    Copy-Item src\pages\AIAgentChat.jsx src\pages\AIAgentChat.step4.bak
Create the folder src\hooks if it does not exist, then copy:
    hooks\useVoice.js   ->  frontend\src\hooks\useVoice.js
    pages\AIAgentChat.jsx -> frontend\src\pages\AIAgentChat.jsx   (replace)
If you changed AIAgentChat.jsx after Step 4, send it to me first.
Vite hot-reloads. If `npm run dev` is not running: cd frontend ; npm run dev

## 2. Use Chrome or Edge (Firefox does not support voice input)
Open http://127.0.0.1:5173 -> AI Assistant. localhost counts as secure, so the mic works.

## 3. Test
1. Empty chat shows 4 chips. Click "Check my CPU usage" -> sends at once.
2. Mic button (next to Send): click -> browser asks for microphone permission -> Allow.
   Red pulsing mic + "Listening…". Say "check my CPU usage": words appear live in the box.
   Tap the mic to stop, then press Send. (Anything you typed before stays in front of what you say.)
3. Tick "Auto-send when I stop speaking", speak again -> it sends by itself.
4. Header: "Voice off" -> click -> "Voice on". Send a message -> NEXUS speaks only the reply text
   (no JSON, no tool badges, no code). Long reply? Click "Stop speaking". Click "Voice on" to mute.
5. Starting the mic stops NEXUS talking, so it never hears itself.
6. While NEXUS works you see bouncing dots + "NEXUS is thinking…" (after 3 s: "Working on it, tools may be running…").
7. Approve/Cancel cards, Memories drawer, Clear chat, plan card: all still work (Approve result is spoken when Voice is on).
8. Refresh: Voice on/off and Auto-send are remembered. Old messages are NOT read aloud on load.
9. F12 console: no red errors.

## Notes
- Chrome/Edge send your voice to their own speech service, so voice input needs internet. Typing never does.
- Recognition language is English (India), en-IN. It works for English and for Tanglish said in English-like sounds,
  but is not perfect on Tamil words. Fix mistakes in the box before sending, or turn Auto-send off.
- Voices come from Windows. Add more in Settings -> Time & language -> Speech.
