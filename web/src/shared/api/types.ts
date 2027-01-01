import type { components } from "./schema.gen";

export type Schemas = components["schemas"];
export type Citation = Schemas["Citation"];
export type ToolCall = Schemas["ToolCall"];
export type SessionSummary = Schemas["SessionSummary"];
export type SessionMessage = Schemas["SessionMessage"];
export type RunStartView = Schemas["RunStartView"];
export type RunMail = Schemas["RunMail"];
export type TrailStep = Schemas["TrailStep"];
export type PendingApproval = Schemas["PendingApproval"];
export type ContextUsage = Schemas["ContextUsage"];
export type LiveTurn = Schemas["LiveTurn"];
export type PlaybookProgress = Schemas["PlaybookProgress"];
export type PlaybookStep = Schemas["PlaybookStep"];
export type ApprovalItem = Schemas["ApprovalItem"];
export type ApprovableBy = Schemas["ApprovableBy"];
export type Tier = ApprovalItem["tier"];
export type UsageEvent = Schemas["UsageEvent"];
export type RuntimeCard = Schemas["RuntimeCard"];
export type RuntimeAgent = Schemas["RuntimeAgent"];
export type WaitingApproval = Schemas["WaitingApproval"];
export type Notice = Schemas["Notice"];
export type NoticeList = Schemas["NoticeList"];
export type UploadResult = Schemas["IngestUploadResult"];
export type AppList = Schemas["AppsResponse"];
export type AppSummary = Schemas["AppSummary"];
export type AppDetail = Schemas["AppDetailResponse"];
export type AppTool = Schemas["AppTool"];
export type AppAccount = Schemas["AppAccount"];
export type AppChoices = Schemas["AppChoices"];
export type AppConnectStarted = Schemas["AppConnectStarted"];
export type AppDisconnected = Schemas["AppDisconnected"];
export type ConnectPrompt = Schemas["ConnectPromptEvent"];
export type Connector = Schemas["ConnectorView"];
export type ConnectorList = Schemas["ConnectorsResponse"];
export type ConnectorDraft = Schemas["ConnectorCreate"];
export type ConnectorChange = Schemas["ConnectorUpdate"];
export type ConnectorTest = Schemas["ConnectorTestResult"];
export type KnowledgeFact = Schemas["KnowledgeFact"];
export type KnowledgeLine = Schemas["KnowledgeLine"];
export type KnowledgePage = Schemas["KnowledgePage"];
export type KnowledgePageList = Schemas["KnowledgePageList"];
export type KnowledgePageDetail = Schemas["KnowledgePageDetail"];
export type KnowledgePageStart = Schemas["KnowledgePageStart"];
export type KnowledgeDecision = Schemas["KnowledgeDecision"];
export type KnowledgeReview = Schemas["KnowledgeReview"];
export type KnowledgeDocumentStatus = Schemas["KnowledgeDocumentStatus"];
export type KnowledgeDocumentList = Schemas["KnowledgeDocumentList"];
export type KnowledgeDocumentChanges = Schemas["KnowledgeDocumentChanges"];
export type KnowledgeDocumentText = Schemas["KnowledgeDocumentText"];
export type KnowledgeBlock = Schemas["KnowledgeBlock"];
export type KnowledgeRelatedList = Schemas["KnowledgeRelatedList"];
export type KnowledgeSearch = Schemas["KnowledgeSearch"];
export type KnowledgeLink = Schemas["KnowledgeLink"];
export type KnowledgeMap = Schemas["KnowledgeMap"];
export type KnowledgeDraft = Schemas["KnowledgeDraft"];
export type KnowledgeDraftList = Schemas["KnowledgeDraftList"];
export type KnowledgeDraftChoice = Schemas["KnowledgeDraftChoice"];
export type KnowledgeDraftsKept = Schemas["KnowledgeDraftsKept"];
export type FinanceOverview = Schemas["FinanceOverview"];
export type OpenHold = Schemas["OpenHold"];
export type LastRun = Schemas["LastRun"];
export type BankCheck = Schemas["BankCheck"];
export type BankCheckLine = Schemas["BankCheckLine"];

export type ChatEvent =
  | Schemas["StatusEvent"]
  | Schemas["TokenEvent"]
  | Schemas["ToolStartEvent"]
  | Schemas["ToolEndEvent"]
  | Schemas["RetryEvent"]
  | Schemas["CompactedEvent"]
  | Schemas["CitationsEvent"]
  | Schemas["FollowupsEvent"]
  | Schemas["SystemNoteEvent"]
  | Schemas["UsageEvent"]
  | Schemas["ApprovalRequiredEvent"]
  | Schemas["DoneEvent"]
  | Schemas["ErrorEvent"];

export type HintFrame = Schemas["HintsHelloEvent"] | Schemas["HintEvent"] | Schemas["HintsByeEvent"];

export type IngestEvent =
  | Schemas["IngestStartedEvent"]
  | Schemas["IngestProgressEvent"]
  | Schemas["IngestDoneEvent"]
  | Schemas["IngestErrorEvent"];
