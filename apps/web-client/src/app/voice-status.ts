"use client";

import { useEffect, useState } from "react";
import { connector, type VoiceStatus } from "@/connector";
import type { ServerVoiceChoices, SpeechOptions } from "./voice-player";
import type { VoiceSettings } from "./voice-settings";

export const NO_VOICE_STATUS: VoiceStatus = {
  stt: false,
  tts_languages: [],
  default_voice: null,
  default_voices: {},
  voices: [],
  cloning: false,
};

let loadedStatus: VoiceStatus = NO_VOICE_STATUS;
let pendingStatus: Promise<VoiceStatus> | null = null;
const statusListeners = new Set<(status: VoiceStatus) => void>();

export function loadVoiceStatus(): Promise<VoiceStatus> {
  pendingStatus ??= connector
    .voiceStatus()
    .then((status) => {
      loadedStatus = status;
      statusListeners.forEach((listener) => listener(status));
      return status;
    })
    .catch(() => {
      pendingStatus = null;
      return NO_VOICE_STATUS;
    });
  return pendingStatus;
}

export function refreshVoiceStatus(): Promise<VoiceStatus> {
  pendingStatus = null;
  return loadVoiceStatus();
}

export function currentVoiceStatus(): VoiceStatus {
  return loadedStatus;
}

export function serverSpeaks(status: VoiceStatus): boolean {
  return status.tts_languages.length > 0;
}

export function useVoiceStatus(): VoiceStatus {
  const [status, setStatus] = useState<VoiceStatus>(loadedStatus);

  useEffect(() => {
    let current = true;
    loadVoiceStatus().then((next) => {
      if (current) setStatus(next);
    });
    statusListeners.add(setStatus);
    return () => {
      current = false;
      statusListeners.delete(setStatus);
    };
  }, []);

  return status;
}

function listedVoice(saved: string | null, status: VoiceStatus): string | undefined {
  if (saved === null) return undefined;
  return status.voices.some((voice) => voice.id === saved) ? saved : undefined;
}

export function chosenServerVoices(settings: VoiceSettings, status: VoiceStatus): ServerVoiceChoices {
  return {
    en: listedVoice(settings.serverVoiceName, status),
    te: listedVoice(settings.serverTeluguVoice, status),
    hi: listedVoice(settings.serverHindiVoice, status),
  };
}

export function speechOptionsFor(settings: VoiceSettings, status: VoiceStatus): SpeechOptions {
  return {
    voices: chosenServerVoices(settings, status),
    speed: settings.serverSpeed,
    serverLanguages: status.tts_languages,
  };
}
