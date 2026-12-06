"use client";

import type { VoiceInfo, VoiceStatus } from "@/connector";
import { getVoicePlayer, type ServerVoiceLanguage } from "../voice-player";
import { speechOptionsFor } from "../voice-status";
import {
  readVoiceSettings,
  SERVER_SPEED_RANGE,
  updateVoiceSettings,
  type VoiceSettings,
} from "../voice-settings";
import { CustomVoices } from "./custom-voices";
import { Field, formatRate, RangeField } from "./settings-fields";
import styles from "./settings.module.css";

type SavedVoiceKey = "serverVoiceName" | "serverTeluguVoice" | "serverHindiVoice";

interface LanguagePicker {
  language: ServerVoiceLanguage;
  name: string;
  savedKey: SavedVoiceKey;
  testPhrase: string;
}

const UNAVAILABLE_COPY = "Ved's server voice is off, so replies use this device's voice.";
const SERVER_SPEED_LABEL = "Speed";
const AUTOMATIC_LABEL = "Automatic";
const LANGUAGE_PICKERS: readonly LanguagePicker[] = [
  {
    language: "en",
    name: "English",
    savedKey: "serverVoiceName",
    testPhrase: "Hello, I'm Ved. How can I help?",
  },
  {
    language: "te",
    name: "Telugu",
    savedKey: "serverTeluguVoice",
    testPhrase: "నమస్కారం, నేను వేద్. నేను మీకు ఎలా సహాయం చేయగలను?",
  },
  {
    language: "hi",
    name: "Hindi",
    savedKey: "serverHindiVoice",
    testPhrase: "नमस्ते, मैं वेद हूँ। मैं आपकी कैसे मदद कर सकता हूँ?",
  },
];

function voicesFor(language: ServerVoiceLanguage, voices: readonly VoiceInfo[]): VoiceInfo[] {
  return voices.filter((voice) => voice.custom || voice.language === language);
}

function automaticLabel(language: ServerVoiceLanguage, status: VoiceStatus): string {
  const defaultId = status.default_voices[language];
  const defaultVoice = status.voices.find((voice) => voice.id === defaultId);
  return defaultVoice ? `${AUTOMATIC_LABEL} (${defaultVoice.label})` : AUTOMATIC_LABEL;
}

function LanguageVoice({
  picker,
  status,
  settings,
}: {
  picker: LanguagePicker;
  status: VoiceStatus;
  settings: VoiceSettings;
}) {
  const saved = settings[picker.savedKey];
  const choices = voicesFor(picker.language, status.voices);
  const selected = choices.some((voice) => voice.id === saved) ? saved : null;

  function testVoice() {
    const player = getVoicePlayer();
    player.unlock();
    player.stop();
    player.enqueue(picker.testPhrase, speechOptionsFor(readVoiceSettings(), status));
  }

  return (
    <div className={styles.group}>
      <Field label={`${picker.name} voice`}>
        <select
          className={styles.select}
          value={selected ?? ""}
          onChange={(event) => updateVoiceSettings({ [picker.savedKey]: event.target.value || null })}
        >
          <option value="">{automaticLabel(picker.language, status)}</option>
          {choices.map((voice) => (
            <option key={voice.id} value={voice.id}>
              {voice.label}
            </option>
          ))}
        </select>
      </Field>
      <button className={styles.secondary} type="button" onClick={testVoice}>
        Test {picker.name} voice
      </button>
    </div>
  );
}

export function ServerVoiceControls({
  status,
  settings,
}: {
  status: VoiceStatus;
  settings: VoiceSettings;
}) {
  if (status.tts_languages.length === 0) return <p className={styles.hint}>{UNAVAILABLE_COPY}</p>;

  const pickers = LANGUAGE_PICKERS.filter((picker) => status.tts_languages.includes(picker.language));

  return (
    <>
      {pickers.map((picker) => (
        <LanguageVoice key={picker.language} picker={picker} status={status} settings={settings} />
      ))}

      <RangeField
        label={SERVER_SPEED_LABEL}
        value={settings.serverSpeed}
        range={SERVER_SPEED_RANGE}
        format={formatRate}
        onChange={(serverSpeed) => updateVoiceSettings({ serverSpeed })}
      />

      {status.cloning && <CustomVoices status={status} />}
    </>
  );
}
