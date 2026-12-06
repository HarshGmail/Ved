"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  type BriefingSettings,
  type BriefingSettingsUpdate,
  connector,
} from "@/connector";
import { Field, ToggleRow } from "./settings-fields";
import styles from "./settings.module.css";

const LOADING_COPY = "Loading your briefing settings…";
const LOAD_FAILED_COPY = "Couldn't load your briefing settings.";
const SAVE_FAILED_COPY = "Couldn't save that.";
const SEND_FAILED_COPY = "Couldn't send a briefing.";
const BRIEFING_LABEL = "Morning briefing";
const BIRTHDAY_LABEL = "Family birthday alerts";
const TIME_LABEL = "Send at";
const SEND_NOW_LABEL = "Send me one now";
const SENDING_LABEL = "Sending…";
const OPEN_BRIEFING_LABEL = "Open it";
const NOTIFICATIONS_HREF = "/settings#notifications";

function describe(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong";
}

function deliveryCopy(devicesReached: number): string {
  if (devicesReached === 0) {
    return "Saved to your chats. No device got a notification, so turn on notifications to get it there.";
  }
  const noun = devicesReached === 1 ? "device" : "devices";
  return `Sent to ${devicesReached} ${noun}.`;
}

export function BriefingControls() {
  const [settings, setSettings] = useState<BriefingSettings | null>(null);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const [saveProblem, setSaveProblem] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [sendProblem, setSendProblem] = useState<string | null>(null);
  const [sentCopy, setSentCopy] = useState<string | null>(null);
  const [sentConversation, setSentConversation] = useState<string | null>(null);
  const latestSave = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    connector.briefingSettings({ signal: controller.signal }).then(setSettings, (caught: unknown) => {
      if (!controller.signal.aborted) setLoadProblem(describe(caught));
    });
    return () => controller.abort();
  }, []);

  const save = useCallback(
    async (update: BriefingSettingsUpdate) => {
      if (!settings) return;
      const previous = settings;
      const saveId = latestSave.current + 1;
      latestSave.current = saveId;
      setSettings({ ...settings, ...update });
      setSaveProblem(null);
      try {
        const saved = await connector.updateBriefingSettings(update);
        if (latestSave.current === saveId) setSettings(saved);
      } catch (caught: unknown) {
        if (latestSave.current !== saveId) return;
        setSettings(previous);
        setSaveProblem(`${SAVE_FAILED_COPY} ${describe(caught)}`);
      }
    },
    [settings],
  );

  const sendNow = useCallback(async () => {
    setSending(true);
    setSendProblem(null);
    setSentCopy(null);
    setSentConversation(null);
    try {
      const result = await connector.sendBriefingNow();
      setSentCopy(deliveryCopy(result.devices_reached));
      setSentConversation(result.conversation_id);
    } catch (caught: unknown) {
      setSendProblem(`${SEND_FAILED_COPY} ${describe(caught)}`);
    } finally {
      setSending(false);
    }
  }, []);

  if (loadProblem) {
    return (
      <p className={styles.hint}>
        {LOAD_FAILED_COPY} {loadProblem}
      </p>
    );
  }
  if (!settings) return <p className={styles.hint}>{LOADING_COPY}</p>;

  return (
    <>
      <div className={styles.group}>
        <ToggleRow
          label={BRIEFING_LABEL}
          checked={settings.enabled}
          onChange={(enabled) => save({ enabled })}
        />
        <p className={styles.hint}>
          A short summary of your day arrives as a notification and opens as a chat you can read
          aloud or reply to. It needs{" "}
          <Link href={NOTIFICATIONS_HREF}>notifications</Link> on this device.
        </p>
      </div>

      <div className={styles.group}>
        <Field label={TIME_LABEL}>
          <input
            className={styles.timeInput}
            type="time"
            value={settings.send_at}
            required
            onChange={(event) => {
              if (event.target.value) save({ send_at: event.target.value });
            }}
          />
        </Field>
        <p className={styles.hint}>Local time in {settings.timezone}.</p>
      </div>

      <div className={styles.group}>
        <ToggleRow
          label={BIRTHDAY_LABEL}
          checked={settings.birthday_alerts}
          onChange={(birthdayAlerts) => save({ birthday_alerts: birthdayAlerts })}
        />
        <p className={styles.hint}>
          At 9:00 on a family member&apos;s birthday, Ved tells you so you can wish them.
        </p>
      </div>

      {saveProblem && (
        <p className={styles.hint} role="alert">
          {saveProblem}
        </p>
      )}

      <div className={styles.group}>
        <button className={styles.primary} type="button" onClick={sendNow} disabled={sending}>
          {sending ? SENDING_LABEL : SEND_NOW_LABEL}
        </button>
        {sentCopy && (
          <p className={styles.hint} role="status">
            {sentCopy}{" "}
            {sentConversation && (
              <Link href={`/?c=${sentConversation}`}>{OPEN_BRIEFING_LABEL}</Link>
            )}
          </p>
        )}
        {sendProblem && (
          <p className={styles.hint} role="alert">
            {sendProblem}
          </p>
        )}
      </div>
    </>
  );
}
