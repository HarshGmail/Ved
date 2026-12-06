export type ServiceState = "ok" | "degraded" | "down";

export interface HealthStatus {
  status: ServiceState;
  version: string;
  database: ServiceState;
}

export interface Me {
  email: string;
  name: string | null;
}

export interface ToolInvocation {
  name: string;
  arguments: Record<string, unknown>;
  failed: boolean;
}

export type PendingActionStatus = "pending" | "approved" | "denied" | "expired";

export interface PendingAction {
  id: string;
  tool_name: string;
  summary: string;
  status: PendingActionStatus;
  created_at: string;
  expires_at: string;
}

export interface PendingActionList {
  actions: PendingAction[];
}

export type ActionDecision = "approve" | "deny";

export interface ActionDecided {
  action_id: string;
  status: PendingActionStatus;
  failed: boolean;
}

export interface AgentReply {
  text: string;
  model: string;
  conversation_id: string;
  tool_calls: ToolInvocation[];
  pending_actions: PendingAction[];
}

export interface ToolStarted {
  name: string;
  arguments: Record<string, unknown>;
}

export interface ToolFinished {
  name: string;
  failed: boolean;
}

export interface Acknowledgement {
  text: string;
}

export interface ReplyStreamHandlers {
  onToken?: (text: string) => void;
  onThinking?: () => void;
  onAcknowledgement?: (acknowledgement: Acknowledgement) => void;
  onTool?: (tool: ToolStarted) => void;
  onToolResult?: (tool: ToolFinished) => void;
  onDecision?: (decision: ActionDecided) => void;
}

export interface PushStatus {
  configured: boolean;
  public_key: string | null;
  subscriptions: number;
}

export interface PushTestResult {
  sent: number;
  expired: number;
}

export interface BriefingSettings {
  enabled: boolean;
  send_at: string;
  birthday_alerts: boolean;
  timezone: string;
}

export interface BriefingSettingsUpdate {
  enabled?: boolean;
  send_at?: string;
  birthday_alerts?: boolean;
}

export interface BriefingSendResult {
  conversation_id: string;
  devices_reached: number;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  created_at: string;
  last_message_at: string;
}

export interface ConversationList {
  conversations: ConversationSummary[];
}

export interface ConversationStatus {
  answering: boolean;
}

export interface TranscriptMessage {
  id: string;
  role: string;
  text: string;
  model: string | null;
  tool_calls: ToolInvocation[];
  created_at: string;
}

export interface ConversationTranscript {
  id: string;
  title: string | null;
  messages: TranscriptMessage[];
}

export type DocumentStatus = "pending" | "indexed" | "failed";

export interface DocumentSummary {
  id: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  page_count: number | null;
  status: DocumentStatus;
  error: string | null;
  created_at: string;
}

export interface DocumentList {
  documents: DocumentSummary[];
}

export interface McpConnection {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  has_token: boolean;
  created_at: string;
}

export interface McpConnectionList {
  connections: McpConnection[];
}

export interface McpConnectionDraft {
  name: string;
  url: string;
  token: string;
}

export interface McpConnectionUpdate {
  enabled?: boolean;
  url?: string;
  token?: string;
}

export interface McpConnectionTest {
  ok: boolean;
  tool_count: number;
  error: string | null;
}

export interface McpConnectionPreset {
  id: string;
  label: string;
  name: string;
  url: string;
  help: string;
}

export interface McpConnectionPresetList {
  presets: McpConnectionPreset[];
}

export interface ClaudeUsage {
  provider: string;
  model: string;
  tracking: boolean;
  balance_usd: number | null;
  balance_set_at: string | null;
  spent_since_balance_usd: number;
  remaining_usd: number | null;
  today_usd: number;
  today_messages: number;
  month_usd: number;
  last_30_days_usd: number;
  can_edit: boolean;
}

export interface VoiceInfo {
  id: string;
  name: string;
  language: string;
  gender: string;
  label: string;
  custom: boolean;
}

export interface VoiceStatus {
  stt: boolean;
  tts_languages: string[];
  default_voice: string | null;
  default_voices: Record<string, string>;
  voices: VoiceInfo[];
  cloning: boolean;
}

export type CustomVoiceGender = "male" | "female";

export interface CustomVoice {
  id: string;
  name: string;
  gender: CustomVoiceGender;
  duration_seconds: number;
  created_at: string;
}

export interface NewCustomVoice {
  audio: Blob;
  filename: string;
  name: string;
  gender: CustomVoiceGender;
  consent: boolean;
}

export interface Transcription {
  text: string;
  language: string;
  duration_seconds: number;
}

export interface FamilyPerson {
  id: string;
  name: string;
  aliases: string[];
  relation: string | null;
  birthday_month: number | null;
  birthday_day: number | null;
  language: string | null;
}

export interface FamilyOverview {
  people: FamilyPerson[];
  me: FamilyPerson | null;
  owner_name: string | null;
}

export interface FamilyNote {
  id: string;
  text: string;
  author_name: string | null;
  created_at: string;
  mine: boolean;
}

export interface FamilyNoteList {
  notes: FamilyNote[];
}

export interface PrivateNote {
  id: string;
  text: string;
  created_at: string;
}

export interface PrivateNoteList {
  notes: PrivateNote[];
}
