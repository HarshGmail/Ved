import type { ActionDecision, PendingAction } from "@/connector";
import styles from "./confirmation-card.module.css";

export type CardPhase =
  | "waiting"
  | "deciding"
  | "approved"
  | "approved-failed"
  | "denied"
  | "closed";

export interface ActionCard {
  action: PendingAction;
  phase: CardPhase;
  note: string | null;
}

export const NO_LONGER_AVAILABLE_COPY = "This request is no longer available.";
export const COULD_NOT_REACH_COPY = "Couldn't reach Ved. Try again.";

const OUTCOME_COPY: Record<Exclude<CardPhase, "waiting" | "closed">, string> = {
  deciding: "Working on it…",
  approved: "Approved and done.",
  "approved-failed": "Approved, but it didn't work.",
  denied: "Denied. Nothing was changed.",
};

export function waitingCard(action: PendingAction): ActionCard {
  return { action, phase: "waiting", note: null };
}

function outcomeFor(card: ActionCard): string | null {
  if (card.phase === "waiting") return card.note;
  if (card.phase === "closed") return card.note ?? NO_LONGER_AVAILABLE_COPY;
  return OUTCOME_COPY[card.phase];
}

interface ConfirmationCardProps {
  card: ActionCard;
  disabled: boolean;
  onDecide: (actionId: string, decision: ActionDecision) => void;
}

export function ConfirmationCard({ card, disabled, onDecide }: ConfirmationCardProps) {
  const open = card.phase === "waiting" && !disabled;
  const outcome = outcomeFor(card);
  const headingId = `confirm-${card.action.id}`;

  return (
    <section className={styles.card} data-phase={card.phase} aria-labelledby={headingId}>
      <p id={headingId} className={styles.heading}>
        Ved wants to
      </p>
      <p className={styles.summary}>{card.action.summary}</p>
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.approve}
          disabled={!open}
          onClick={() => onDecide(card.action.id, "approve")}
        >
          Approve
        </button>
        <button
          type="button"
          className={styles.deny}
          disabled={!open}
          onClick={() => onDecide(card.action.id, "deny")}
        >
          Deny
        </button>
      </div>
      {outcome && (
        <p
          className={styles.outcome}
          data-tone={card.phase === "approved-failed" || card.note ? "danger" : undefined}
          role="status"
        >
          {outcome}
        </p>
      )}
    </section>
  );
}
