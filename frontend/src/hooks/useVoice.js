import { useCallback, useEffect, useRef, useState } from "react";

/* Browser-only voice: Web Speech API. No packages, no API keys, no cost. */

export function usePersistentState(key, initial) {
  const [value, setValue] = useState(() => {
    try {
      const raw = window.localStorage.getItem(key);
      return raw === null ? initial : JSON.parse(raw);
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch {}
  }, [key, value]);
  return [value, setValue];
}

const MIC_ERRORS = {
  "not-allowed": "Microphone access is blocked. Allow it from the lock icon in the address bar, then try again.",
  "service-not-allowed": "Microphone access is blocked. Allow it from the lock icon in the address bar, then try again.",
  "no-speech": "I didn't hear anything. Tap the mic and try again.",
  "audio-capture": "No microphone found. Check that one is connected and enabled.",
  network: "Voice input needs an internet connection (the browser sends audio to its speech service).",
};

/* ---------- Speech to text ---------- */
export function useSpeechInput({ onInterim, onDone, lang = "en-IN" }) {
  const Ctor = typeof window !== "undefined" ? window.SpeechRecognition || window.webkitSpeechRecognition : null;
  const [listening, setListening] = useState(false);
  const [error, setError] = useState("");
  const recRef = useRef(null);
  const cb = useRef({ onInterim, onDone });
  cb.current = { onInterim, onDone }; // always call the latest callbacks

  const start = useCallback(() => {
    if (!Ctor || recRef.current) return;
    setError("");
    const rec = new Ctor();
    rec.lang = lang;
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;
    let transcript = "";
    rec.onresult = (e) => {
      transcript = Array.from(e.results)
        .map((r) => r[0].transcript)
        .join(" ")
        .trim();
      cb.current.onInterim?.(transcript);
    };
    rec.onerror = (e) => {
      if (e.error !== "aborted") setError(MIC_ERRORS[e.error] || `Voice input error: ${e.error}`);
    };
    rec.onend = () => {
      recRef.current = null;
      setListening(false);
      cb.current.onDone?.(transcript);
    };
    recRef.current = rec;
    try {
      rec.start();
      setListening(true);
    } catch {
      recRef.current = null;
      setError("Could not start the microphone. Try again.");
    }
  }, [Ctor, lang]);

  const stop = useCallback(() => recRef.current?.stop(), []);

  useEffect(
    () => () => {
      const r = recRef.current;
      if (r) {
        r.onend = r.onerror = r.onresult = null;
        r.abort();
      }
    },
    []
  );

  return { supported: !!Ctor, listening, error, start, stop, clearError: () => setError("") };
}

/* ---------- Text to speech ---------- */

/** Turn a reply into something worth reading aloud (no markdown, no code, no raw JSON). */
export function toSpeakable(text) {
  let t = (text || "").trim();
  if (!t) return "";
  if (/^[{[]/.test(t)) {
    try {
      JSON.parse(t);
      return "";
    } catch {}
  }
  t = t
    .replace(/```[\s\S]*?```/g, " code omitted. ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "link")
    .replace(/[*_#>~|]/g, "")
    .replace(/\s+/g, " ")
    .trim();
  return t.slice(0, 2000);
}

function chunk(text, max = 180) {
  // Chrome stops long utterances after ~15 s, so speak sentence-sized pieces.
  const sentences = text.match(/[^.!?\n]+[.!?]*\s*/g) || [text];
  const out = [];
  let cur = "";
  for (const s of sentences) {
    if ((cur + s).length > max && cur) {
      out.push(cur.trim());
      cur = "";
    }
    cur += s;
    while (cur.length > max) {
      out.push(cur.slice(0, max).trim());
      cur = cur.slice(max);
    }
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

export function useSpeechOutput({ lang = "en-IN" } = {}) {
  const supported =
    typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
  const [speaking, setSpeaking] = useState(false);
  const gen = useRef(0);

  const stop = useCallback(() => {
    gen.current += 1; // invalidates callbacks of the utterances being cancelled
    if (supported) window.speechSynthesis.cancel();
    setSpeaking(false);
  }, [supported]);

  const speak = useCallback(
    (text) => {
      if (!supported) return;
      const clean = toSpeakable(text);
      if (!clean) return;
      window.speechSynthesis.cancel();
      const myGen = ++gen.current;
      const parts = chunk(clean);
      parts.forEach((part, i) => {
        const u = new window.SpeechSynthesisUtterance(part);
        u.lang = lang;
        if (i === 0) u.onstart = () => gen.current === myGen && setSpeaking(true);
        const done = () => {
          if (gen.current === myGen && i === parts.length - 1) setSpeaking(false);
        };
        u.onend = done;
        u.onerror = done;
        window.speechSynthesis.speak(u);
      });
    },
    [supported, lang]
  );

  useEffect(() => () => supported && window.speechSynthesis.cancel(), [supported]);

  return { supported, speaking, speak, stop };
}
