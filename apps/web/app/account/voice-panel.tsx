"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import type { Draft } from "./approval-panel";
import { audioPlayback, microphoneRecorder, speechPath, speechRequest, SpeechFailure } from "./speech";
import { speechCue, spokenSummary, voiceCommand, voicePrompt, voiceResult, type VoiceResult } from "./voice-command";

const speechErrors = {
  unsupported: "Microphone recording is unavailable. Use a supported browser over HTTPS or type your command.",
  permission: "Allow microphone access in your browser and operating system.",
  silence: "No speech was recognized. Try again or type your command.",
  timeout: "Speech took too long. Try again or use text.",
  unavailable: "Speech could not finish. Try again or use text.",
  disabled: "Hosted speech is unavailable. You can still type your command.",
  limit: "The recording is too large. Try a shorter command.",
  too_long: "The transcript is too long. Try a shorter command or type it.",
  rate: "Speech is temporarily rate limited. Wait before trying again or use text.",
  playback: "Playback could not start. Press Play response again or read the result on screen.",
};

const commandErrors: Record<string, string> = {
  reconnect: "Reconnect Google Workspace and submit the command again.",
  insufficient: "Grant the required read access in Google Workspace.",
  gmail_read_required: "Enable Gmail workflows and grant Gmail read access.",
  calendar_availability_required: "Connect Calendar availability before requesting slots.",
  forbidden: "The Workspace connection or policy denied this request.",
  rate_limited: "Too many requests. Wait before trying again.",
  timeout: "Workspace took too long. Try again.",
};

type Metrics = {
  transcription?: number;
  agent?: number;
  request?: number;
  synthesis?: number;
  total?: number;
};

const control = "font-medium underline disabled:opacity-50";
const elapsed = (started: number) => Math.max(0, Math.round(performance.now() - started));
const speechError = (error: unknown) => speechErrors[error instanceof SpeechFailure ? error.code : "unavailable"];

export function VoicePanel({ csrfToken, signal, emailTarget, onSessionEnded, onStageApproval, writeAccess }: {
  csrfToken: string;
  signal: AbortSignal;
  emailTarget: string | null;
  onSessionEnded: () => void;
  onStageApproval?: (draft: Draft) => void;
  writeAccess: { gmail: boolean; calendar: boolean };
}) {
  const [input] = useState(microphoneRecorder);
  const [output] = useState(audioPlayback);
  const [availability, setAvailability] = useState<"loading" | "enabled" | "disabled" | "unavailable">("loading");
  const [syntheticOnly, setSyntheticOnly] = useState(false);
  const [phase, setPhase] = useState<"idle" | "opening" | "recording" | "transcribing" | "running">("idle");
  const [playback, setPlayback] = useState<"idle" | "starting" | "playing" | "paused">("idle");
  const [transcript, setTranscript] = useState("");
  const [result, setResult] = useState<VoiceResult | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [day, setDay] = useState("");
  const [confirmedFor, setConfirmedFor] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [metrics, setMetrics] = useState<Metrics>({});
  const pending = useRef<AbortController | null>(null);
  const speaking = useRef<AbortController | null>(null);
  const journey = useRef<number | null>(null);
  const microphone = useRef<{ started: number; duration: number } | null>(null);
  const stoppedAt = useRef<number | null>(null);
  const playbackAudio = useRef<Blob | null>(null);

  useEffect(() => {
    const local = new AbortController();
    const scope = AbortSignal.any([signal, local.signal]);
    void fetch(`${speechPath}/status`, {
      cache: "no-store", redirect: "error", signal: AbortSignal.any([scope, AbortSignal.timeout(5000)]),
    }).then(async (response) => {
      if (scope.aborted) return;
      if (response.status === 401) { onSessionEnded(); return; }
      const status: unknown = response.ok ? await response.json() : null;
      if (scope.aborted) return;
      if (status && typeof status === "object" && "enabled" in status && typeof status.enabled === "boolean" &&
        "synthetic_only" in status && typeof status.synthetic_only === "boolean") {
        setAvailability(status.enabled ? "enabled" : "disabled");
        setSyntheticOnly(status.synthetic_only);
      } else {
        setAvailability("unavailable");
      }
    }).catch(() => { if (!scope.aborted) setAvailability("unavailable"); });
    return () => local.abort();
  }, [onSessionEnded, signal]);

  useEffect(() => {
    function suspend() {
      pending.current?.abort();
      speaking.current?.abort();
      playbackAudio.current = null;
    }
    function visibility() {
      if (document.hidden) suspend();
    }
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", suspend);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", suspend);
      suspend();
    };
  }, []);

  function stopPlayback() {
    speaking.current?.abort();
    speaking.current = null;
    setPlayback("idle");
  }

  async function record() {
    if (pending.current || signal.aborted || availability !== "enabled") return;
    stopPlayback();
    const controller = new AbortController();
    pending.current = controller;
    const scope = AbortSignal.any([signal, controller.signal]);
    const started = performance.now();
    stoppedAt.current = null;
    setError("");
    setPhase("opening");
    try {
      const wav = await input.record(scope,
        () => { if (!scope.aborted) setPhase("recording"); },
        () => {
          if (!scope.aborted) {
            stoppedAt.current ??= performance.now();
            setPhase("transcribing");
          }
        });
      if (scope.aborted) return;
      const response = await speechRequest("transcribe", wav, csrfToken, scope, onSessionEnded);
      const { text } = await response.json() as { text: string };
      if (scope.aborted) return;
      const duration = elapsed(stoppedAt.current ?? started);
      setTranscript(text);
      setResult(null);
      playbackAudio.current = null;
      microphone.current = { started, duration };
      setMetrics({ transcription: duration });
    } catch (failure) {
      if (!scope.aborted) setError(speechError(failure));
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        if (!signal.aborted) setPhase("idle");
      }
    }
  }

  function stopRecording() {
    stoppedAt.current = performance.now();
    setPhase("transcribing");
    input.stop();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || signal.aborted) return;
    const command = voiceCommand(transcript, { target: selected ?? emailTarget, day, confirmed });
    if (typeof command === "string") { setError(command); return; }
    stopPlayback();
    playbackAudio.current = null;
    const controller = new AbortController();
    pending.current = controller;
    const scope = AbortSignal.any([signal, controller.signal]);
    const deadline = AbortSignal.timeout(17_000);
    const started = event.timeStamp;
    const capture = microphone.current;
    const endToEnd = capture?.started ?? started;
    microphone.current = null;
    setError("");
    setResult(null);
    setMetrics({ transcription: capture?.duration });
    setPhase("running");
    try {
      const response = await fetch(command.route, {
        method: "POST", cache: "no-store", redirect: "error",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
        body: JSON.stringify(command.body), signal: AbortSignal.any([scope, deadline]),
      });
      if (scope.aborted) return;
      if (response.status === 401) { onSessionEnded(); return; }
      const payload: unknown = await response.json();
      if (scope.aborted) return;
      const value = response.ok && voiceResult(command, payload);
      if (!value) {
        const code = typeof payload === "object" && payload && "code" in payload ? payload.code : null;
        setError(typeof code === "string" && Object.hasOwn(commandErrors, code)
          ? commandErrors[code] : "Workspace could not complete the command. Try again.");
        return;
      }
      const duration = /^workspace;dur=(\d{1,8}(?:\.\d{1,3})?)$/.exec(response.headers.get("Server-Timing") ?? "")?.[1];
      setMetrics({
        transcription: capture?.duration, agent: duration === undefined ? undefined : Number(duration),
        request: elapsed(started), total: elapsed(endToEnd),
      });
      journey.current = endToEnd;
      setResult(value);
    } catch {
      if (!scope.aborted) setError(deadline.aborted
        ? "Workspace took too long. Try again." : "Workspace could not be reached. Check your connection and try again.");
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        if (!signal.aborted) setPhase("idle");
      }
    }
  }

  async function play() {
    if (pending.current || signal.aborted || !result || availability !== "enabled") return;
    stopPlayback();
    const controller = new AbortController();
    speaking.current = controller;
    const scope = AbortSignal.any([signal, controller.signal]);
    const started = performance.now();
    setPlayback("starting");
    setError("");
    try {
      let audio = playbackAudio.current;
      if (!audio) {
        const response = await speechRequest("synthesize", JSON.stringify({ cue: speechCue(result) }),
          csrfToken, scope, onSessionEnded);
        audio = await response.blob();
        if (scope.aborted) return;
        playbackAudio.current = audio;
      }
      await output.play(audio, scope, () => {
        if (scope.aborted) return;
        setPlayback("playing");
        const synthesis = elapsed(started);
        const total = elapsed(journey.current ?? started);
        setMetrics((previous) => ({ ...previous, synthesis, total }));
      });
    } catch (failure) {
      if (!scope.aborted) setError(speechError(failure));
    } finally {
      if (speaking.current === controller) {
        speaking.current = null;
        if (!signal.aborted) setPlayback("idle");
      }
    }
  }

  const busy = phase !== "idle";
  const speechEnabled = availability === "enabled";
  const target = selected ?? emailTarget;
  const confirmation = target && day ? `${target}:${day}` : null;
  const confirmed = confirmation !== null && confirmation === confirmedFor;
  return (
    <section aria-labelledby="voice-heading" className="mt-6 space-y-3 border-t border-slate-200 pt-5 text-sm">
      <h3 id="voice-heading" className="text-base font-semibold">Voice commands</h3>
      <p id="voice-help">{voicePrompt} Review the transcript before submitting.</p>
      {speechEnabled && <p>Audio is sent to Google Gemini for transcription when recording stops. Speak a short command and avoid reading private content aloud. Playback uses a generated voice.</p>}
      {speechEnabled && syntheticOnly && <aside aria-label="Development environment"
        className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-950">
        <strong>Free Tier development test.</strong> Speak only synthetic test commands. Google may use submitted audio to improve its services.
      </aside>}
      {availability === "loading" && <p role="status">Checking speech availability…</p>}
      {["disabled", "unavailable"].includes(availability) && <p role="status">{speechErrors.disabled}</p>}
      <div className="flex flex-wrap gap-4">
        <button type="button" className={control} disabled={busy || !speechEnabled} onClick={() => void record()}>Record command</button>
        {phase === "recording" && <button type="button" className={control} onClick={stopRecording}>Stop recording</button>}
        {busy && phase !== "running" && <button type="button" className={control}
          onClick={() => pending.current?.abort()}>Cancel recording</button>}
      </div>
      {busy && <p role="status">{{
        opening: "Preparing the microphone…", recording: "Recording…",
        transcribing: "Finishing the transcript…", running: "Running the Workspace command…",
      }[phase]}</p>}
      <form onSubmit={(event) => void submit(event)} className="space-y-2">
        <label className="block">Command transcript
          <textarea aria-describedby="voice-help" className="block w-full rounded border border-slate-400 p-2"
            required maxLength={240} rows={2} disabled={busy} value={transcript} onChange={(event) => {
              setTranscript(event.target.value);
              setError("");
            }} />
        </label>
        <label className="block">Meeting date for slots or a scheduling reply
          <input type="date" className="ml-2 rounded border border-slate-400 px-2"
            value={day} disabled={busy} onChange={(event) => { setDay(event.target.value); setConfirmedFor(null); }} />
        </label>
        {target && <div>
          <p>Incoming email selected. Say or type “Draft reply with available times”.</p>
          <label><input type="checkbox" checked={confirmed} disabled={busy}
            onChange={(event) => setConfirmedFor(event.target.checked ? confirmation : null)} /> Confirm the selected date and 30-minute duration</label>
        </div>}
        <button type="submit" className={control} disabled={busy || !transcript.trim()}>Submit command</button>
      </form>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {result && <div className="space-y-2 rounded-lg border border-slate-200 p-3">
        <p role="status">{spokenSummary(result)}</p>
        {result.kind === "gmail" && <ul className="space-y-2">
          {result.data.items.map((item) => <li className="break-words" key={item.message_id}>
            <strong>{item.subject || "(No subject)"}</strong>
            {item.excerpt && <p>{item.excerpt}</p>}
            {item.direction === "inbound" && <button type="button" className={control} onClick={() => {
              setSelected(item.message_id);
              setConfirmedFor(null);
            }}>Select for scheduling reply</button>}
          </li>)}
        </ul>}
        {result.kind === "calendar" && <>
          <ul className="space-y-2">{result.data.events.map((item) => <li className="break-words" key={item.id}>
            {item.title || "(Untitled event)"} · {item.all_day
              ? `All day ${item.date_start} to ${item.date_end} (exclusive)`
              : new Date(item.start).toLocaleString()}
          </li>)}</ul>
          <ul>{result.data.slots.map(({ start, end }) => <li key={start}>
            {new Date(start).toLocaleString()} to {new Date(end).toLocaleString()}
            {onStageApproval && writeAccess.calendar && <button type="button" className={`ml-2 ${control}`}
              onClick={() => onStageApproval({ kind: "calendar_create", values: {
                start, end, zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
              } })}>Review invitation in approvals</button>}
          </li>)}</ul>
          {result.data.proposal && <label className="block">Local scheduling reply
            <textarea className="block w-full rounded border p-2" readOnly rows={4} value={result.data.proposal} />
          </label>}
          {onStageApproval && writeAccess.gmail && result.data.proposal && result.data.source_message_id && <button type="button"
            className={control} onClick={() => onStageApproval({ kind: "gmail_reply", values: {
              target: result.data.source_message_id ?? "", body: result.data.proposal ?? "",
            } })}>Review scheduling reply in approvals</button>}
        </>}
        <div className="flex flex-wrap gap-4" aria-label="Spoken response">
          <button type="button" className={control} disabled={busy || !speechEnabled || playback !== "idle"}
            onClick={() => void play()}>Play response</button>
          <button type="button" className={control} disabled={playback !== "playing" && playback !== "paused"} onClick={() => {
            if (playback === "playing") { output.pause(); setPlayback("paused"); }
            if (playback === "paused") void output.resume().catch((failure) => setError(speechError(failure)));
          }}>{playback === "paused" ? "Resume" : "Pause"}</button>
          <button type="button" className={control} disabled={playback === "idle"} onClick={stopPlayback}>Stop playback</button>
          <button type="button" className={control} disabled={busy || metrics.synthesis === undefined}
            onClick={() => void play()}>Replay response</button>
        </div>
        {playback !== "idle" && <p role="status">{{
          starting: "Preparing spoken response…", playing: "Playing spoken response…", paused: "Playback paused.",
        }[playback]}</p>}
      </div>}
      {Object.values(metrics).some((value) => value !== undefined) && <p className="text-slate-600" aria-label="Command timings">
        {[
          ["Transcription", metrics.transcription], ["Backend workflow", metrics.agent],
          ["Request", metrics.request], ["Synthesis start", metrics.synthesis], ["End to end", metrics.total],
        ].filter(([, value]) => value !== undefined).map(([label, value]) => `${label} ${value} ms`).join(" · ")}
      </p>}
    </section>
  );
}
