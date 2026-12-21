/**
 * Code-split declarative registry mapping each editorial block type to its
 * lazy-loaded renderer, wrapped in a safe ErrorBoundary + Suspense skeleton.
 */

import * as React from "react";

import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import { RichResponseFallback } from "@/components/chat/editorial/primitives";
import type { NewEditorialBlock } from "@/components/chat/editorial/types";

const NewsEditorialCard = React.lazy(() => import("@/components/chat/editorial/renderers/NewsEditorialCard"));
const TechComparisonCard = React.lazy(() => import("@/components/chat/editorial/renderers/TechComparisonCard"));
const SystemHealthCard = React.lazy(() => import("@/components/chat/editorial/renderers/SystemHealthCard"));
const ProjectBriefCard = React.lazy(() => import("@/components/chat/editorial/renderers/ProjectBriefCard"));
const AcademicLessonCard = React.lazy(() => import("@/components/chat/editorial/renderers/AcademicLessonCard"));
const FinanceBriefCard = React.lazy(() => import("@/components/chat/editorial/renderers/FinanceBriefCard"));
const TravelItineraryCard = React.lazy(() => import("@/components/chat/editorial/renderers/TravelItineraryCard"));
const DiagnosticReportCard = React.lazy(() => import("@/components/chat/editorial/renderers/DiagnosticReportCard"));
const DailyBriefingCard = React.lazy(() => import("@/components/chat/editorial/renderers/DailyBriefingCard"));

function EditorialSkeleton() {
  return (
    <div
      aria-busy="true"
      aria-label="Loading visual report"
      className="my-2.5 h-32 w-full animate-pulse rounded-2xl border-2 border-[var(--border-default)] bg-[var(--surface-2)]/65"
    />
  );
}

export function EditorialBlockRegistry({
  block,
  onPinCard,
  onSendPrompt,
}: {
  block: NewEditorialBlock;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}) {
  const title = "headline" in block ? block.headline : block.title;

  let content: React.ReactNode = null;
  switch (block.type) {
    case "news_editorial":
      content = <NewsEditorialCard block={block} onPinCard={onPinCard} onSendPrompt={onSendPrompt} />;
      break;
    case "tech_comparison":
      content = <TechComparisonCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "system_health_brief":
      content = <SystemHealthCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "project_brief":
      content = <ProjectBriefCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "academic_lesson":
      content = <AcademicLessonCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "finance_brief":
      content = <FinanceBriefCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "travel_itinerary":
      content = <TravelItineraryCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "diagnostic_report":
      content = <DiagnosticReportCard block={block} onSendPrompt={onSendPrompt} />;
      break;
    case "daily_briefing":
      content = <DailyBriefingCard block={block} onSendPrompt={onSendPrompt} />;
      break;
  }

  return (
    <RichResponseFallback title={title}>
      <React.Suspense fallback={<EditorialSkeleton />}>{content}</React.Suspense>
    </RichResponseFallback>
  );
}
