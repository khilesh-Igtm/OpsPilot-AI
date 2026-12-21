type SpeechFailureCode = "unsupported" | "permission" | "silence" | "timeout" | "unavailable" |
  "disabled" | "limit" | "too_long" | "rate" | "playback";

export class SpeechFailure extends Error {
  constructor(readonly code: SpeechFailureCode) { super(code); }
}

export const speechPath = "/api/v1/speech";
const rate = 16_000;
const maxSamples = rate * 15;

async function toWav(parts: Blob[], signal: AbortSignal) {
  if (!parts.length) throw new SpeechFailure("silence");
  const bytes = await new Blob(parts, { type: parts[0].type }).arrayBuffer();
  signal.throwIfAborted();
  const context = new OfflineAudioContext(1, 1, rate);
  const audio = await context.decodeAudioData(bytes);
  signal.throwIfAborted();
  if (!audio.length) throw new SpeechFailure("silence");
  const count = Math.min(audio.length, maxSamples);
  const wav = new DataView(new ArrayBuffer(44 + count * 2));
  function tag(offset: number, name: string) {
    for (let i = 0; i < 4; i++) wav.setUint8(offset + i, name.charCodeAt(i));
  }
  tag(0, "RIFF");
  wav.setUint32(4, wav.byteLength - 8, true);
  tag(8, "WAVE");
  tag(12, "fmt ");
  wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true);
  wav.setUint16(22, 1, true);
  wav.setUint32(24, rate, true);
  wav.setUint32(28, rate * 2, true);
  wav.setUint16(32, 2, true);
  wav.setUint16(34, 16, true);
  tag(36, "data");
  wav.setUint32(40, count * 2, true);
  const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
  for (let i = 0; i < count; i++) {
    let sample = 0;
    for (const channel of channels) sample += channel[i];
    wav.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, sample / channels.length)) * 32767), true);
  }
  return new Blob([wav.buffer], { type: "audio/wav" });
}

export function microphoneRecorder() {
  let stopActive: (() => void) | null = null;
  return {
    async record(signal: AbortSignal, onListening: () => void, onCaptured: () => void): Promise<Blob> {
      if (!window.isSecureContext || typeof navigator.mediaDevices?.getUserMedia !== "function" ||
        typeof MediaRecorder !== "function" || typeof OfflineAudioContext !== "function") {
        throw new SpeechFailure("unsupported");
      }
      signal.throwIfAborted();
      return new Promise((resolve, reject) => {
        let finished = false;
        let stream: MediaStream | undefined;
        let recorder: MediaRecorder | undefined;
        let size = 0;
        const parts: Blob[] = [];
        let timer = window.setTimeout(() => fail("timeout"), 20_000);
        const abort = () => fail("unavailable");
        function release() {
          if (recorder) {
            recorder.ondataavailable = recorder.onstop = recorder.onerror = null;
            if (recorder.state !== "inactive") recorder.stop();
          }
          stream?.getTracks().forEach((track) => track.stop());
        }
        function settle() {
          finished = true;
          window.clearTimeout(timer);
          signal.removeEventListener("abort", abort);
          stopActive = null;
          release();
        }
        function fail(code: SpeechFailureCode) {
          if (finished) return;
          settle();
          reject(new SpeechFailure(code));
        }
        signal.addEventListener("abort", abort, { once: true });
        void navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } }).then((mic) => {
          if (finished) { mic.getTracks().forEach((track) => track.stop()); return; }
          stream = mic;
          const recording = new MediaRecorder(mic, { audioBitsPerSecond: 64_000 });
          recorder = recording;
          stopActive = () => {
            if (recording.state === "inactive") return;
            window.clearTimeout(timer);
            timer = window.setTimeout(() => fail("timeout"), 3000);
            recording.stop();
          };
          recording.ondataavailable = ({ data }) => {
            size += data.size;
            if (size > 1_048_576) { fail("limit"); return; }
            if (data.size) parts.push(data);
          };
          recording.onerror = () => fail("unavailable");
          recording.onstop = () => {
            release();
            onCaptured();
            void toWav(parts, signal).then((wav) => {
              if (finished) return;
              settle();
              resolve(wav);
            }).catch((reason: unknown) => fail(reason instanceof SpeechFailure ? reason.code : "unavailable"));
          };
          recording.start(250);
          window.clearTimeout(timer);
          timer = window.setTimeout(() => stopActive?.(), 14_500);
          onListening();
        }).catch((error: unknown) => {
          fail(error instanceof DOMException && ["NotAllowedError", "NotFoundError", "NotReadableError"].includes(error.name)
            ? "permission" : "unavailable");
        });
      });
    },
    stop() { stopActive?.(); },
  };
}

export function audioPlayback() {
  let active: HTMLAudioElement | null = null;
  return {
    async play(blob: Blob, signal: AbortSignal, onPlaying: () => void): Promise<void> {
      signal.throwIfAborted();
      const audio = new Audio();
      const url = URL.createObjectURL(blob);
      active = audio;
      return new Promise((resolve, reject) => {
        const timer = window.setTimeout(() => fail("timeout"), 45_000);
        function finish() {
          window.clearTimeout(timer);
          signal.removeEventListener("abort", cancel);
          audio.onplaying = audio.onended = audio.onerror = null;
          audio.pause();
          audio.removeAttribute("src");
          audio.load();
          URL.revokeObjectURL(url);
          if (active === audio) active = null;
        }
        function fail(code: SpeechFailureCode) { finish(); reject(new SpeechFailure(code)); }
        const cancel = () => { finish(); resolve(); };
        signal.addEventListener("abort", cancel, { once: true });
        audio.onplaying = onPlaying;
        audio.onerror = () => fail("playback");
        audio.onended = () => { finish(); resolve(); };
        audio.src = url;
        void audio.play().catch(() => { if (!signal.aborted && active === audio) fail("playback"); });
      });
    },
    pause() { active?.pause(); },
    async resume() {
      try { await active?.play(); } catch { throw new SpeechFailure("playback"); }
    },
  };
}

export async function speechRequest(
  operation: "transcribe" | "synthesize", body: Blob | string, csrfToken: string,
  signal: AbortSignal, onSessionEnded: () => void,
) {
  const deadline = AbortSignal.timeout(16_000);
  try {
    const response = await fetch(`${speechPath}/${operation}`, {
      method: "POST", body, cache: "no-store", redirect: "error",
      headers: { "Content-Type": operation === "transcribe" ? "audio/wav" : "application/json", "X-CSRF-Token": csrfToken },
      signal: AbortSignal.any([signal, deadline]),
    });
    if (response.ok) return response;
    if (response.status === 401 && !signal.aborted) onSessionEnded();
    const failure: unknown = await response.json();
    const code = failure && typeof failure === "object" && "code" in failure ? failure.code : null;
    if (code === "speech_disabled") throw new SpeechFailure("disabled");
    if (code === "no_speech") throw new SpeechFailure("silence");
    if (code === "transcript_too_long") throw new SpeechFailure("too_long");
    if (response.status === 413) throw new SpeechFailure("limit");
    if (response.status === 429) throw new SpeechFailure("rate");
    if (response.status === 504) throw new SpeechFailure("timeout");
    throw new SpeechFailure("unavailable");
  } catch (error) {
    if (error instanceof SpeechFailure) throw error;
    throw new SpeechFailure(deadline.aborted ? "timeout" : "unavailable");
  }
}
