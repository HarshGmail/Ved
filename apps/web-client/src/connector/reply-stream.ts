import { StreamError } from "./errors";
import type { EventStreamClient, SseEvent } from "./sse";
import type {
  Acknowledgement,
  ActionDecided,
  ActionDecision,
  AgentReply,
  ReplyStreamHandlers,
  ToolFinished,
  ToolStarted,
} from "./types";

export interface ReplyStreamRequest {
  prompt: string;
  conversationId?: string;
  voice?: boolean;
  handlers: ReplyStreamHandlers;
  signal?: AbortSignal;
  idleTimeoutMs: number;
}

export interface DecisionStreamRequest {
  actionId: string;
  decision: ActionDecision;
  handlers: ReplyStreamHandlers;
  signal?: AbortSignal;
  idleTimeoutMs: number;
}

interface EventStreamTarget {
  path: string;
  body?: unknown;
  handlers: ReplyStreamHandlers;
  signal?: AbortSignal;
  idleTimeoutMs: number;
}

interface StreamOutcome {
  reply?: AgentReply;
  failure?: string;
}

const REPLY_STREAM_PATH = "/agent/message/stream";
const ENDED_WITHOUT_REPLY = "The reply stream ended before Ved finished answering.";
const MALFORMED_EVENT = "Ved sent a reply event that could not be read.";

export function agentMessageBody(prompt: string, conversationId?: string, voice?: boolean) {
  return {
    prompt,
    conversation_id: conversationId ?? null,
    ...(voice ? { voice: true } : {}),
  };
}

function parsePayload(data: string): unknown {
  try {
    return JSON.parse(data);
  } catch {
    throw new StreamError(MALFORMED_EVENT);
  }
}

export function decisionPath(actionId: string, decision: ActionDecision): string {
  return `/pending-actions/${actionId}/${decision}`;
}

export function createReplyStream(postEventStream: EventStreamClient) {
  async function streamReply(request: EventStreamTarget): Promise<AgentReply> {
    const outcome: StreamOutcome = {};
    const { handlers } = request;

    function onEvent({ event, data }: SseEvent) {
      if (outcome.reply || outcome.failure) return;
      const payload = parsePayload(data);
      switch (event) {
        case "token":
          handlers.onToken?.((payload as { text: string }).text);
          break;
        case "thinking":
          handlers.onThinking?.();
          break;
        case "ack":
          handlers.onAcknowledgement?.(payload as Acknowledgement);
          break;
        case "tool":
          handlers.onTool?.(payload as ToolStarted);
          break;
        case "tool_result":
          handlers.onToolResult?.(payload as ToolFinished);
          break;
        case "decided":
          handlers.onDecision?.(payload as ActionDecided);
          break;
        case "done":
          outcome.reply = payload as AgentReply;
          break;
        case "error":
          outcome.failure = (payload as { detail: string }).detail;
          break;
      }
    }

    await postEventStream({
      path: request.path,
      body: request.body,
      onEvent,
      signal: request.signal,
      idleTimeoutMs: request.idleTimeoutMs,
    });

    if (outcome.failure !== undefined) throw new StreamError(outcome.failure);
    if (outcome.reply === undefined) throw new StreamError(ENDED_WITHOUT_REPLY);
    return outcome.reply;
  }

  return {
    streamMessage: (request: ReplyStreamRequest) =>
      streamReply({
        path: REPLY_STREAM_PATH,
        body: agentMessageBody(request.prompt, request.conversationId, request.voice),
        handlers: request.handlers,
        signal: request.signal,
        idleTimeoutMs: request.idleTimeoutMs,
      }),
    streamDecision: (request: DecisionStreamRequest) =>
      streamReply({
        path: decisionPath(request.actionId, request.decision),
        handlers: request.handlers,
        signal: request.signal,
        idleTimeoutMs: request.idleTimeoutMs,
      }),
  };
}
