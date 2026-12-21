/**
 * Typed contracts for Friday's Adaptive Editorial Response Architecture.
 *
 * Every category shares a single Memphis + Editorial visual language while
 * keeping its own information structure and layout composition.
 * All external URLs are sanitized to `https?://` in `validate.ts`.
 */

export type EditorialCategoryKey =
  | "news"
  | "weather"
  | "tech"
  | "health"
  | "project"
  | "academic"
  | "finance"
  | "travel"
  | "diagnostic"
  | "briefing";

export interface EditorialSourceRef {
  label: string;
  url?: string;
  date?: string;
  articleTitle?: string;
  accessLevel?: "snippet" | "full_article";
  kind?: "official" | "independent" | "connected" | "user_provided" | "analysis";
}

export interface EditorialMetricItem {
  label: string;
  value: string;
  detail?: string;
  status?: "healthy" | "degraded" | "offline" | "positive" | "warning" | "neutral";
}

/* ------------------------------------------------------------------ */
/* 1. News & Current Events — Digital Newsroom                        */
/* ------------------------------------------------------------------ */
export type NewsEvidenceKind = "confirmed" | "analysis" | "allegation" | "speculation";

export interface NewsStoryItem {
  title: string;
  summary?: string;
  source: string;
  date?: string;
  tag?: string;
  url?: string;
  imageUrl?: string;
  articleTitle?: string;
  whyItMatters?: string;
  impact?: string;
  statusText?: string;
  evidenceKind?: NewsEvidenceKind;
  accessLevel?: "snippet" | "full_article";
  extraSources?: EditorialSourceRef[];
}

export interface NewsEditorialBlock {
  type: "news_editorial";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  editionLabel?: string;
  generatedAt?: string;
  topics?: string[];
  accessNote?: string;
  headline: string;
  summary?: string;
  heroStory: NewsStoryItem;
  stories: NewsStoryItem[];
  timeline?: Array<{ when: string; title: string; detail?: string; source?: string; url?: string }>;
  sources?: EditorialSourceRef[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 2. Hardware & Technology Comparison — Interactive Tech Review      */
/* ------------------------------------------------------------------ */
export interface TechProductItem {
  name: string;
  tagline?: string;
  price?: string;
  badge?: string;
  specs?: Array<{ label: string; value: string }>;
  pros?: string[];
  cons?: string[];
  bestFor?: string;
}

export interface TechBenchmarkItem {
  metric: string;
  unit?: string;
  sourceKind?: "spec" | "benchmark" | "estimate";
  higherIsBetter?: boolean;
  values: Record<string, number>;
}

export interface TechComparisonBlock {
  type: "tech_comparison";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  summary?: string;
  products: TechProductItem[];
  benchmarks?: TechBenchmarkItem[];
  specRows?: Array<{ label: string; values: string[] }>;
  compatibilityWarnings?: string[];
  verdict?: string;
  sources?: EditorialSourceRef[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 3. System Health & Infrastructure — Ops Instrument Briefing        */
/* ------------------------------------------------------------------ */
export type InfraStatus = "healthy" | "degraded" | "offline" | "online" | "unknown";

export interface InfraNodeItem {
  name: string;
  role?: string;
  ip?: string;
  status: InfraStatus;
  latencyMs?: number;
  cpuPct?: number;
  memPct?: number;
  diskPct?: number;
  note?: string;
}

export interface SystemHealthBriefBlock {
  type: "system_health_brief";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  headline: string;
  overallStatus: "healthy" | "degraded" | "offline" | "unknown";
  lastChecked: string;
  dataNote?: string;
  metrics: EditorialMetricItem[];
  nodes: InfraNodeItem[];
  incidents?: Array<{ title: string; severity?: "high" | "medium" | "low"; detail: string }>;
  unavailableIntegrations?: string[];
  recommendations?: string[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 4. Project & Development Progress — Visual Progress Report         */
/* ------------------------------------------------------------------ */
export interface ProjectMilestone {
  title: string;
  date?: string;
  status: "done" | "in_progress" | "pending" | "blocked";
  detail?: string;
}

export interface ProjectTaskItem {
  title: string;
  status: "completed" | "in_progress" | "planned" | "blocked";
  tag?: string;
  note?: string;
}

export interface ProjectBriefBlock {
  type: "project_brief";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  status: string;
  summary?: string;
  completionPct?: number;
  milestones?: ProjectMilestone[];
  tasks: ProjectTaskItem[];
  testingStatus?: string;
  deployStatus?: string;
  nextActions?: string[];
  sources?: EditorialSourceRef[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 5. Academic & Learning Experience — Interactive Lesson             */
/* ------------------------------------------------------------------ */
export interface AcademicLessonBlock {
  type: "academic_lesson";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  subject?: string;
  concept: string;
  summary: string;
  sections: Array<{ heading: string; body: string; example?: string }>;
  flashcards?: Array<{ front: string; back: string }>;
  quiz?: Array<{
    question: string;
    options: string[];
    answerIndex: number;
    explanation?: string;
  }>;
  references?: EditorialSourceRef[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 6. Personal Finance & Expense Analysis — Restrained Ledger Brief   */
/* ------------------------------------------------------------------ */
export interface FinanceBriefBlock {
  type: "finance_brief";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  period?: string;
  dataOrigin: "connected" | "user_provided";
  currency: string;
  summaryMetrics: EditorialMetricItem[];
  categories: Array<{ label: string; amount: number; pct?: number; note?: string }>;
  cashflow?: Array<{ label: string; income?: number; expense?: number }>;
  bills?: Array<{ name: string; due?: string; amount: number; status?: "paid" | "due" | "overdue" }>;
  observations?: string[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 7. Travel & Itinerary Experience — Route-Led Trip Planner          */
/* ------------------------------------------------------------------ */
export interface TravelItineraryBlock {
  type: "travel_itinerary";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  destination: string;
  duration?: string;
  summary?: string;
  routeStops: Array<{ name: string; note?: string; weather?: string; eta?: string }>;
  days: Array<{
    day: string;
    title: string;
    items: Array<{ time?: string; title: string; detail?: string; cost?: string }>;
  }>;
  budgetNote?: string;
  trafficNote?: string;
  notes?: string[];
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 8. Technical Troubleshooting & Diagnostics                         */
/* ------------------------------------------------------------------ */
export interface DiagnosticReportBlock {
  type: "diagnostic_report";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  title: string;
  symptom: string;
  severity: "low" | "medium" | "high" | "critical";
  evidence: string[];
  causes: Array<{
    title: string;
    confidence: "confirmed" | "likely" | "hypothesis";
    basis: string;
    detail?: string;
  }>;
  steps: Array<{
    title: string;
    risk: "low" | "medium" | "high";
    detail: string;
    command?: string;
  }>;
  checklist?: Array<{ label: string; done?: boolean }>;
  follow_ups?: string[];
}

/* ------------------------------------------------------------------ */
/* 9. Daily Personal Briefing — Unified Today Bento                   */
/* ------------------------------------------------------------------ */
export interface DailyBriefingBlock {
  type: "daily_briefing";
  version?: number;
  language?: "id" | "en";
  eyebrow?: string;
  headline: string;
  dateLabel?: string;
  weatherSummary?: string;
  weatherNote?: string;
  focusSummary?: string;
  agenda: Array<{ time?: string; title: string; source?: string; priority?: "high" | "medium" | "low" }>;
  reminders: Array<{ title: string; due?: string; priority?: "high" | "medium" | "low" }>;
  projects?: Array<{ name: string; status: string; next?: string }>;
  commitments?: string[];
  nextActions?: string[];
  follow_ups?: string[];
}

export type NewEditorialBlock =
  | NewsEditorialBlock
  | TechComparisonBlock
  | SystemHealthBriefBlock
  | ProjectBriefBlock
  | AcademicLessonBlock
  | FinanceBriefBlock
  | TravelItineraryBlock
  | DiagnosticReportBlock
  | DailyBriefingBlock;

export type NewEditorialBlockType = NewEditorialBlock["type"];
