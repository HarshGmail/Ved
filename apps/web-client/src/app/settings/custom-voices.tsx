"use client";

import { type ChangeEvent, type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { connector, type CustomVoice, type CustomVoiceGender, type VoiceStatus } from "@/connector";
import {
  MAX_SAMPLE_SECONDS,
  MIN_SAMPLE_SECONDS,
  sampleRecordingSupported,
  type SampleRecording,
  startSampleRecording,
} from "../sample-recording";
import { getVoicePlayer } from "../voice-player";
import { refreshVoiceStatus, speechOptionsFor } from "../voice-status";
import { type ListenLanguage, readVoiceSettings } from "../voice-settings";
import { Field } from "./settings-fields";
import { type ScriptLanguage, VOICE_SCRIPTS } from "./voice-scripts";
import styles from "./settings.module.css";

interface Sample {
  blob: Blob;
  filename: string;
  seconds: number | null;
}

const HEADING = "Custom voices";
const EXPLANATION =
  "Record or upload a clear 10 to 60 second sample and Ved will speak in that voice, in English, Telugu or Hindi. The sample and what is learned from it stay on Ved's server, only you can use them, and deleting a voice deletes both. Each sentence is re-voiced from a standard voice, so custom voices start speaking a little later than the standard ones.";
const CONSENT_LABEL = "This is my voice, or this person has agreed to it";
const LOAD_FAILED_COPY = "Couldn't load your custom voices.";
const NO_VOICES_COPY = "No custom voices yet.";
const NAME_PLACEHOLDER = "Name, for example Dad";
const GENDER_PLACEHOLDER = "Choose…";
const TEST_PHRASE = "Hello, I'm Ved. How can I help?";
const RECORD_LABEL = "Record a sample";
const SAMPLE_NAME_FALLBACK = "sample";
const SHORT_SAMPLE_COPY = `Record at least ${MIN_SAMPLE_SECONDS} seconds.`;
const GENDER_LABELS: Record<CustomVoiceGender, string> = { male: "Male", female: "Female" };
const NAME_MAX_LENGTH = 40;

type SampleMode = "free" | "script";

interface Choice<T extends string> {
  value: T;
  label: string;
}

const SAMPLE_MODE_LEGEND = "How to record";
const SAMPLE_MODE_CHOICES: readonly Choice<SampleMode>[] = [
  { value: "free", label: "Speak freely" },
  { value: "script", label: "Read a script" },
];
const SCRIPT_LANGUAGE_LEGEND = "Script language";
const SCRIPT_LANGUAGE_CHOICES: readonly Choice<ScriptLanguage>[] = [
  { value: "en", label: "English" },
  { value: "te", label: "తెలుగు" },
  { value: "hi", label: "हिन्दी" },
];
const SHOW_ANOTHER_LABEL = "Show another";

function describe(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong";
}

function formatSeconds(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

function recordingFilename(blob: Blob): string {
  const extension = blob.type.includes("mp4") ? "mp4" : "webm";
  return `${SAMPLE_NAME_FALLBACK}.${extension}`;
}

function scriptLanguageFor(listenLang: ListenLanguage): ScriptLanguage {
  if (listenLang === "te-IN") return "te";
  if (listenLang === "hi-IN") return "hi";
  return "en";
}

function useCustomVoiceList() {
  const [voices, setVoices] = useState<CustomVoice[]>([]);
  const [failed, setFailed] = useState(false);

  const reload = useCallback(() => {
    connector
      .customVoices()
      .then((list) => {
        setVoices(list);
        setFailed(false);
      })
      .catch(() => setFailed(true));
  }, []);

  useEffect(reload, [reload]);

  return { voices, failed, reload };
}

function VoiceRow({
  voice,
  status,
  onDeleted,
}: {
  voice: CustomVoice;
  status: VoiceStatus;
  onDeleted: () => void;
}) {
  const [error, setError] = useState<string | null>(null);

  function test() {
    const player = getVoicePlayer();
    player.unlock();
    player.stop();
    const options = speechOptionsFor(readVoiceSettings(), status);
    player.enqueue(TEST_PHRASE, { ...options, voices: { en: `custom:${voice.id}` } });
  }

  async function remove() {
    if (!window.confirm(`Delete the voice "${voice.name}" and its sample?`)) return;
    try {
      await connector.deleteCustomVoice(voice.id);
      onDeleted();
    } catch (failure: unknown) {
      setError(describe(failure));
    }
  }

  return (
    <li className={styles.voiceRow}>
      <span className={styles.voiceName}>
        {voice.name}
        <span className={styles.voiceMeta}>
          {GENDER_LABELS[voice.gender]}, {formatSeconds(voice.duration_seconds)}
        </span>
      </span>
      <button className={styles.secondary} type="button" onClick={test}>
        Test
      </button>
      <button className={styles.secondary} type="button" onClick={remove}>
        Delete
      </button>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

function SegmentedChoice<T extends string>({
  legend,
  name,
  choices,
  value,
  disabled,
  rowClassName,
  onChange,
}: {
  legend: string;
  name: string;
  choices: readonly Choice<T>[];
  value: T;
  disabled: boolean;
  rowClassName: string;
  onChange: (value: T) => void;
}) {
  return (
    <fieldset className={styles.segments} disabled={disabled}>
      <legend className={styles.visuallyHidden}>{legend}</legend>
      <div className={rowClassName}>
        {choices.map((choice) => (
          <label
            key={choice.value}
            className={styles.segment}
            data-checked={choice.value === value || undefined}
          >
            <input
              className={styles.radio}
              type="radio"
              name={name}
              value={choice.value}
              checked={choice.value === value}
              onChange={() => onChange(choice.value)}
            />
            {choice.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function SamplePicker({
  sample,
  onSample,
}: {
  sample: Sample | null;
  onSample: (sample: Sample | null) => void;
}) {
  const [recordingSeconds, setRecordingSeconds] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<SampleMode>("free");
  const [scriptLanguage, setScriptLanguage] = useState<ScriptLanguage>(() =>
    scriptLanguageFor(readVoiceSettings().listenLang),
  );
  const [scriptIndex, setScriptIndex] = useState(0);
  const recording = useRef<SampleRecording | null>(null);
  const lastSeconds = useRef(0);

  useEffect(() => () => recording.current?.cancel(), []);

  function finish(blob: Blob) {
    recording.current = null;
    setRecordingSeconds(null);
    onSample({ blob, filename: recordingFilename(blob), seconds: lastSeconds.current });
  }

  async function start() {
    setError(null);
    onSample(null);
    try {
      recording.current = await startSampleRecording((seconds) => {
        lastSeconds.current = seconds;
        setRecordingSeconds(seconds);
      }, finish);
      setRecordingSeconds(0);
    } catch (failure: unknown) {
      setError(describe(failure));
    }
  }

  async function stop() {
    const active = recording.current;
    if (!active) return;
    finish(await active.stop());
  }

  function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setError(null);
    onSample({ blob: file, filename: file.name, seconds: null });
  }

  function chooseScriptLanguage(next: ScriptLanguage) {
    setScriptLanguage(next);
    setScriptIndex(0);
  }

  function showAnotherScript() {
    setScriptIndex((index) => (index + 1) % VOICE_SCRIPTS[scriptLanguage].length);
  }

  const isRecording = recordingSeconds !== null;
  const tooShort = sample?.seconds != null && sample.seconds < MIN_SAMPLE_SECONDS;

  return (
    <div className={styles.group}>
      <SegmentedChoice
        legend={SAMPLE_MODE_LEGEND}
        name="sample-mode"
        choices={SAMPLE_MODE_CHOICES}
        value={mode}
        disabled={isRecording}
        rowClassName={styles.segmentRowPair}
        onChange={setMode}
      />
      {mode === "script" && (
        <>
          <SegmentedChoice
            legend={SCRIPT_LANGUAGE_LEGEND}
            name="script-language"
            choices={SCRIPT_LANGUAGE_CHOICES}
            value={scriptLanguage}
            disabled={isRecording}
            rowClassName={styles.segmentRow}
            onChange={chooseScriptLanguage}
          />
          <div className={styles.card}>
            <p className={styles.scriptText} lang={scriptLanguage}>
              {VOICE_SCRIPTS[scriptLanguage][scriptIndex]}
            </p>
            <button
              className={styles.secondary}
              type="button"
              onClick={showAnotherScript}
              disabled={isRecording}
            >
              {SHOW_ANOTHER_LABEL}
            </button>
          </div>
        </>
      )}
      <div className={styles.buttonRow}>
        {sampleRecordingSupported() &&
          (isRecording ? (
            <button className={styles.secondary} type="button" onClick={stop}>
              Stop ({formatSeconds(recordingSeconds)} of {formatSeconds(MAX_SAMPLE_SECONDS)})
            </button>
          ) : (
            <button className={styles.secondary} type="button" onClick={start}>
              {RECORD_LABEL}
            </button>
          ))}
        <label className={styles.secondary}>
          Upload a file
          <input
            className={styles.visuallyHidden}
            type="file"
            accept="audio/*"
            onChange={upload}
            disabled={isRecording}
          />
        </label>
      </div>
      {sample && (
        <p className={styles.hint} role="status">
          {sample.filename} ready
          {sample.seconds !== null ? ` (${formatSeconds(sample.seconds)})` : ""}
        </p>
      )}
      {tooShort && (
        <p className={styles.error} role="alert">
          {SHORT_SAMPLE_COPY}
        </p>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function NewVoiceForm({ onCreated }: { onCreated: () => void }) {
  const [name, setName] = useState("");
  const [gender, setGender] = useState<CustomVoiceGender | "">("");
  const [consent, setConsent] = useState(false);
  const [sample, setSample] = useState<Sample | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sampleTooShort = sample?.seconds != null && sample.seconds < MIN_SAMPLE_SECONDS;
  const ready = name.trim() !== "" && gender !== "" && consent && sample !== null && !sampleTooShort;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setSaving(true);
    setError(null);
    try {
      await connector.createCustomVoice({
        audio: sample.blob,
        filename: sample.filename,
        name: name.trim(),
        gender,
        consent,
      });
      setName("");
      setGender("");
      setConsent(false);
      setSample(null);
      onCreated();
    } catch (failure: unknown) {
      setError(describe(failure));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className={styles.group} onSubmit={submit}>
      <Field label="Name">
        <input
          className={styles.textInput}
          type="text"
          value={name}
          maxLength={NAME_MAX_LENGTH}
          placeholder={NAME_PLACEHOLDER}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Field label="Sounds more like">
        <select
          className={styles.select}
          value={gender}
          onChange={(event) => setGender(event.target.value as CustomVoiceGender | "")}
        >
          <option value="">{GENDER_PLACEHOLDER}</option>
          <option value="male">{GENDER_LABELS.male}</option>
          <option value="female">{GENDER_LABELS.female}</option>
        </select>
      </Field>
      <SamplePicker sample={sample} onSample={setSample} />
      <label className={styles.checkRow}>
        <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
        <span>{CONSENT_LABEL}</span>
      </label>
      <button className={styles.primary} type="submit" disabled={!ready || saving}>
        {saving ? "Creating…" : "Create voice"}
      </button>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

export function CustomVoices({ status }: { status: VoiceStatus }) {
  const { voices, failed, reload } = useCustomVoiceList();

  const changed = useCallback(() => {
    reload();
    void refreshVoiceStatus();
  }, [reload]);

  return (
    <div className={styles.subsection}>
      <h3 className={styles.subheading}>{HEADING}</h3>
      <p className={styles.hint}>{EXPLANATION}</p>
      {failed && <p className={styles.hint}>{LOAD_FAILED_COPY}</p>}
      {voices.length === 0 && !failed && <p className={styles.hint}>{NO_VOICES_COPY}</p>}
      {voices.length > 0 && (
        <ul className={styles.voiceList}>
          {voices.map((voice) => (
            <VoiceRow key={voice.id} voice={voice} status={status} onDeleted={changed} />
          ))}
        </ul>
      )}
      <NewVoiceForm onCreated={changed} />
    </div>
  );
}
