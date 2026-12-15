import { switchToMicrophoneAudio } from "./audio-session";
import {
  MicrophoneUnavailableError,
  microphoneError,
  preferredMimeType,
  recordingSupported,
  releaseStream,
} from "./voice-recording";

export interface SampleRecording {
  stop: () => Promise<Blob>;
  cancel: () => void;
}

export const MIN_SAMPLE_SECONDS = 10;
export const MAX_SAMPLE_SECONDS = 60;

const TICK_MS = 250;
const SAMPLE_CONSTRAINTS: MediaStreamConstraints = { audio: { noiseSuppression: true } };
const MILLISECONDS_PER_SECOND = 1000;
const UNSUPPORTED_COPY = "This browser can't record audio. Upload a file instead.";

export function sampleRecordingSupported(): boolean {
  return recordingSupported();
}

export async function startSampleRecording(
  onTick: (seconds: number) => void,
  onLimitReached: (sample: Blob) => void,
): Promise<SampleRecording> {
  if (!recordingSupported()) throw new MicrophoneUnavailableError(UNSUPPORTED_COPY);
  let stream: MediaStream;
  try {
    switchToMicrophoneAudio();
    stream = await navigator.mediaDevices.getUserMedia(SAMPLE_CONSTRAINTS);
  } catch (error: unknown) {
    throw microphoneError(error);
  }

  const mimeType = preferredMimeType();
  const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  const chunks: Blob[] = [];
  const startedAt = Date.now();
  let finished: ((sample: Blob) => void) | null = null;
  let cancelled = false;

  const elapsedSeconds = () => (Date.now() - startedAt) / MILLISECONDS_PER_SECOND;

  const timer = setInterval(() => {
    const seconds = elapsedSeconds();
    onTick(seconds);
    if (seconds >= MAX_SAMPLE_SECONDS) {
      clearInterval(timer);
      recorder.stop();
    }
  }, TICK_MS);

  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };
  recorder.onstop = () => {
    clearInterval(timer);
    releaseStream(stream);
    if (cancelled) return;
    const sample = new Blob(chunks, { type: recorder.mimeType });
    if (finished) finished(sample);
    else onLimitReached(sample);
  };
  recorder.start();

  return {
    stop: () =>
      new Promise<Blob>((resolve) => {
        finished = resolve;
        if (recorder.state === "inactive") {
          resolve(new Blob(chunks, { type: recorder.mimeType }));
          return;
        }
        recorder.stop();
      }),
    cancel: () => {
      cancelled = true;
      clearInterval(timer);
      if (recorder.state !== "inactive") recorder.stop();
      else releaseStream(stream);
    },
  };
}
