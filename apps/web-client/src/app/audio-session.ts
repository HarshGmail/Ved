type AudioSessionType = "auto" | "playback" | "play-and-record";

interface AudioSessionNavigator {
  audioSession?: { type: AudioSessionType };
}

function setAudioSessionType(type: AudioSessionType): void {
  if (typeof navigator === "undefined") return;
  const session = (navigator as AudioSessionNavigator).audioSession;
  if (session && session.type !== type) session.type = type;
}

export function switchToSpeakerAudio(): void {
  setAudioSessionType("playback");
}

export function switchToMicrophoneAudio(): void {
  setAudioSessionType("play-and-record");
}
