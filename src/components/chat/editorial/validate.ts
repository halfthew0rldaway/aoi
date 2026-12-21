/**
 * Strict runtime validation & URL sanitization for Adaptive Editorial blocks.
 * Returns `null` on invalid, incomplete, or unsafe payloads so chat falls back
 * gracefully to ordinary readable Markdown prose.
 */

import type {
  AcademicLessonBlock,
  DailyBriefingBlock,
  DiagnosticReportBlock,
  EditorialMetricItem,
  EditorialSourceRef,
  FinanceBriefBlock,
  InfraStatus,
  NewsEditorialBlock,
  NewsEvidenceKind,
  NewsStoryItem,
  NewEditorialBlock,
  ProjectBriefBlock,
  SystemHealthBriefBlock,
  TechComparisonBlock,
  TravelItineraryBlock,
} from "@/components/chat/editorial/types";

export const NEW_EDITORIAL_BLOCK_TYPES = new Set<string>([
  "news_editorial",
  "tech_comparison",
  "system_health_brief",
  "project_brief",
  "academic_lesson",
  "finance_brief",
  "travel_itinerary",
  "diagnostic_report",
  "daily_briefing",
]);

function isStr(v: unknown): v is string {
  return typeof v === "string" && v.trim().length > 0;
}

function str(v: unknown, max = 240): string {
  return isStr(v) ? v.trim().slice(0, max) : "";
}

function optStr(v: unknown, max = 240): string | undefined {
  return isStr(v) ? v.trim().slice(0, max) : undefined;
}

function safeUrl(v: unknown): string | undefined {
  if (!isStr(v)) return undefined;
  const trimmed = v.trim();
  return /^https?:\/\/[^\s"'<>]+$/i.test(trimmed) ? trimmed : undefined;
}

function num(v: unknown): number | undefined {
  if (typeof v !== "number" || !Number.isFinite(v)) return undefined;
  return v;
}

function langOf(v: unknown): "id" | "en" {
  return v === "en" ? "en" : "id";
}

function cleanFollowUps(v: unknown): string[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out = v.filter(isStr).map((s) => s.trim().slice(0, 100)).slice(0, 4);
  return out.length > 0 ? out : undefined;
}

function cleanSources(v: unknown, limit = 16): EditorialSourceRef[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: EditorialSourceRef[] = [];
  for (const row of v.slice(0, limit)) {
    if (isStr(row)) {
      out.push({ label: row.trim().slice(0, 64) });
    } else if (row && typeof row === "object") {
      const r = row as Record<string, unknown>;
      const label = str(r.label ?? r.name, 64);
      if (!label) continue;
      const kind =
        r.kind === "official" ||
        r.kind === "independent" ||
        r.kind === "connected" ||
        r.kind === "user_provided" ||
        r.kind === "analysis"
          ? r.kind
          : undefined;
      const accessLevel =
        r.accessLevel === "full_article" || r.accessLevel === "snippet"
          ? r.accessLevel
          : undefined;
      out.push({
        label,
        url: safeUrl(r.url),
        date: optStr(r.date, 48),
        articleTitle: optStr(r.articleTitle, 180),
        accessLevel,
        kind,
      });
    }
  }
  return out.length > 0 ? out : undefined;
}

function cleanMetrics(v: unknown): EditorialMetricItem[] {
  if (!Array.isArray(v)) return [];
  const out: EditorialMetricItem[] = [];
  for (const row of v.slice(0, 6)) {
    if (!row || typeof row !== "object") continue;
    const r = row as Record<string, unknown>;
    const label = str(r.label, 48);
    const value = isStr(r.value) ? r.value.trim().slice(0, 48) : typeof r.value === "number" ? String(r.value) : "";
    if (!label || !value) continue;
    const rawStatus = r.status ?? r.tone;
    const status =
      rawStatus === "healthy" ||
      rawStatus === "degraded" ||
      rawStatus === "offline" ||
      rawStatus === "positive" ||
      rawStatus === "warning" ||
      rawStatus === "neutral"
        ? rawStatus
        : undefined;
    out.push({ label, value, detail: optStr(r.detail, 80), status });
  }
  return out;
}

function cleanStory(row: unknown): NewsStoryItem | null {
  if (!row || typeof row !== "object") return null;
  const r = row as Record<string, unknown>;
  const title = str(r.title ?? r.headline, 180);
  if (!title) return null;
  const ek: NewsEvidenceKind | undefined =
    r.evidenceKind === "confirmed" ||
    r.evidenceKind === "analysis" ||
    r.evidenceKind === "allegation" ||
    r.evidenceKind === "speculation"
      ? r.evidenceKind
      : undefined;
  const accessLevel =
    r.accessLevel === "full_article" || r.accessLevel === "snippet"
      ? r.accessLevel
      : undefined;
  return {
    title,
    summary: optStr(r.summary, 420),
    source: str(r.source, 56) || "Source",
    date: optStr(r.date, 48),
    tag: optStr(r.tag, 32),
    url: safeUrl(r.url),
    imageUrl: safeUrl(r.imageUrl),
    articleTitle: optStr(r.articleTitle, 180),
    whyItMatters: optStr(r.whyItMatters, 400),
    impact: optStr(r.impact, 400),
    statusText: optStr(r.statusText, 240),
    evidenceKind: ek,
    accessLevel,
    extraSources: cleanSources(r.extraSources, 6),
  };
}

/**
 * Salvage a truncated `news_editorial` JSON payload (e.g. an output-capped live turn
 * cut off mid-`sources[]` or mid-URL) by trimming back to the last complete section
 * and re-running full strict schema validation & URL sanitization.
 */
export function tryRecoverTruncatedNewsBlock(rawJson: string): NewsEditorialBlock | null {
  if (!rawJson.includes('"news_editorial"')) return null;
  const tryParse = (candidate: string): NewsEditorialBlock | null => {
    try {
      const parsed = JSON.parse(candidate) as Record<string, unknown>;
      if (!parsed || typeof parsed !== "object" || parsed.type !== "news_editorial") return null;
      const validated = parseNewEditorialBlock(parsed);
      return validated?.type === "news_editorial" ? validated : null;
    } catch {
      return null;
    }
  };

  for (const key of ["sources", "timeline"] as const) {
    const idx = rawJson.search(new RegExp(`,\\s*"${key}"\\s*:`));
    if (idx > 0) {
      const recovered = tryParse(`${rawJson.slice(0, idx).trimEnd().replace(/,+$/, "")}\n}`);
      if (recovered) return recovered;
    }
  }

  const storiesStart = rawJson.search(/"stories"\s*:\s*\[/);
  if (storiesStart !== -1) {
    let cursor = rawJson.length;
    for (let i = 0; i < 12; i += 1) {
      const brace = rawJson.lastIndexOf("}", cursor - 1);
      if (brace <= storiesStart) break;
      const recovered = tryParse(`${rawJson.slice(0, brace + 1).trimEnd().replace(/,+$/, "")}]}`);
      if (recovered) return recovered;
      cursor = brace;
    }
  }
  return null;
}

export function parseNewEditorialBlock(parsed: Record<string, unknown>): NewEditorialBlock | null {
  switch (parsed.type) {
    case "news_editorial": {
      const heroStory = cleanStory(parsed.heroStory);
      if (!heroStory) return null;
      const stories = Array.isArray(parsed.stories)
        ? parsed.stories.map(cleanStory).filter((s): s is NewsStoryItem => Boolean(s)).slice(0, 11)
        : [];
      const timeline = Array.isArray(parsed.timeline)
        ? parsed.timeline
            .filter((t): t is Record<string, unknown> => Boolean(t && typeof t === "object"))
            .map((t) => ({
              when: str(t.when, 48),
              title: str(t.title, 140),
              detail: optStr(t.detail, 260),
              source: optStr(t.source, 64),
              url: safeUrl(t.url),
            }))
            .filter((t) => t.when && t.title)
            .slice(0, 12)
        : undefined;
      const topics = Array.isArray(parsed.topics)
        ? parsed.topics.filter(isStr).map((t) => t.trim().slice(0, 32)).slice(0, 8)
        : undefined;
      return {
        type: "news_editorial",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        editionLabel: optStr(parsed.editionLabel, 64),
        generatedAt: optStr(parsed.generatedAt, 64),
        topics: topics && topics.length > 0 ? topics : undefined,
        accessNote: optStr(parsed.accessNote, 360),
        headline: str(parsed.headline, 160) || heroStory.title,
        summary: optStr(parsed.summary, 360),
        heroStory,
        stories,
        timeline: timeline && timeline.length > 0 ? timeline : undefined,
        sources: cleanSources(parsed.sources, 16),
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies NewsEditorialBlock;
    }

    case "tech_comparison": {
      const title = str(parsed.title, 140);
      if (!title || !Array.isArray(parsed.products)) return null;
      const products = parsed.products
        .filter((p): p is Record<string, unknown> => Boolean(p && typeof p === "object"))
        .map((p) => {
          const name = str(p.name, 80);
          if (!name) return null;
          const specs = Array.isArray(p.specs)
            ? p.specs
                .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object"))
                .map((s) => ({ label: str(s.label, 48), value: str(s.value, 96) }))
                .filter((s) => s.label && s.value)
                .slice(0, 8)
            : undefined;
          return {
            name,
            tagline: optStr(p.tagline, 120),
            price: optStr(p.price, 48),
            badge: optStr(p.badge, 32),
            specs,
            pros: Array.isArray(p.pros) ? p.pros.filter(isStr).map((x) => x.trim().slice(0, 120)).slice(0, 5) : undefined,
            cons: Array.isArray(p.cons) ? p.cons.filter(isStr).map((x) => x.trim().slice(0, 120)).slice(0, 5) : undefined,
            bestFor: optStr(p.bestFor, 120),
          };
        })
        .filter((x): x is NonNullable<typeof x> => Boolean(x))
        .slice(0, 8);
      if (products.length < 1) return null;
      const benchmarks = Array.isArray(parsed.benchmarks)
        ? parsed.benchmarks
            .filter((b): b is Record<string, unknown> => Boolean(b && typeof b === "object"))
            .map((b) => {
              const metric = str(b.metric, 72);
              const vals = b.values && typeof b.values === "object" ? (b.values as Record<string, unknown>) : {};
              const cleanedVals: Record<string, number> = {};
              for (const [k, v] of Object.entries(vals)) {
                const n = num(v);
                if (n != null && n >= 0) cleanedVals[k.slice(0, 80)] = n;
              }
              if (!metric || Object.keys(cleanedVals).length === 0) return null;
              const sourceKind: "spec" | "benchmark" | "estimate" =
                b.sourceKind === "spec" || b.sourceKind === "benchmark" || b.sourceKind === "estimate"
                  ? b.sourceKind
                  : "benchmark";
              return {
                metric,
                unit: optStr(b.unit, 20),
                sourceKind,
                higherIsBetter: b.higherIsBetter !== false,
                values: cleanedVals,
              };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 8)
        : undefined;
      const specRows = Array.isArray(parsed.specRows)
        ? parsed.specRows
            .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === "object"))
            .map((r) => ({
              label: str(r.label, 56),
              values: Array.isArray(r.values) ? r.values.slice(0, 8).map((x) => (x != null ? String(x).trim().slice(0, 96) : "—")) : [],
            }))
            .filter((r) => r.label && r.values.length > 0)
            .slice(0, 14)
        : undefined;
      return {
        type: "tech_comparison",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        summary: optStr(parsed.summary, 300),
        products,
        benchmarks: benchmarks && benchmarks.length > 0 ? benchmarks : undefined,
        specRows: specRows && specRows.length > 0 ? specRows : undefined,
        compatibilityWarnings: Array.isArray(parsed.compatibilityWarnings)
          ? parsed.compatibilityWarnings.filter(isStr).map((w) => w.trim().slice(0, 160)).slice(0, 4)
          : undefined,
        verdict: optStr(parsed.verdict, 320),
        sources: cleanSources(parsed.sources),
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies TechComparisonBlock;
    }

    case "system_health_brief": {
      const headline = str(parsed.headline, 160);
      if (!headline || !Array.isArray(parsed.nodes)) return null;
      const nodes = parsed.nodes
        .filter((n): n is Record<string, unknown> => Boolean(n && typeof n === "object"))
        .map((n) => {
          const name = str(n.name, 64);
          if (!name) return null;
          const st: InfraStatus =
            n.status === "online" ||
            n.status === "healthy" ||
            n.status === "degraded" ||
            n.status === "offline"
              ? n.status
              : "unknown";
          return {
            name,
            role: optStr(n.role, 40),
            ip: optStr(n.ip, 45),
            status: st,
            latencyMs: num(n.latencyMs),
            cpuPct: num(n.cpuPct),
            memPct: num(n.memPct),
            diskPct: num(n.diskPct),
            note: optStr(n.note, 180),
          };
        })
        .filter((x): x is NonNullable<typeof x> => Boolean(x))
        .slice(0, 16);
      if (nodes.length === 0) return null;
      const overallStatus =
        parsed.overallStatus === "healthy" ||
        parsed.overallStatus === "degraded" ||
        parsed.overallStatus === "offline"
          ? parsed.overallStatus
          : "unknown";
      return {
        type: "system_health_brief",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        headline,
        overallStatus,
        lastChecked: str(parsed.lastChecked, 64) || "Not recorded",
        dataNote: optStr(parsed.dataNote, 180),
        metrics: cleanMetrics(parsed.metrics),
        nodes,
        incidents: Array.isArray(parsed.incidents)
          ? parsed.incidents
              .filter((i): i is Record<string, unknown> => Boolean(i && typeof i === "object"))
              .map((i) => {
                const severity: "high" | "medium" | "low" =
                  i.severity === "high" || i.severity === "medium" || i.severity === "low" ? i.severity : "medium";
                return {
                  title: str(i.title, 100),
                  severity,
                  detail: str(i.detail, 240),
                };
              })
              .filter((i) => i.title && i.detail)
              .slice(0, 6)
          : undefined,
        unavailableIntegrations: Array.isArray(parsed.unavailableIntegrations)
          ? parsed.unavailableIntegrations.filter(isStr).map((s) => s.trim().slice(0, 80)).slice(0, 6)
          : undefined,
        recommendations: Array.isArray(parsed.recommendations)
          ? parsed.recommendations.filter(isStr).map((s) => s.trim().slice(0, 180)).slice(0, 5)
          : undefined,
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies SystemHealthBriefBlock;
    }

    case "project_brief": {
      const title = str(parsed.title, 140);
      if (!title) return null;
      const tasks = Array.isArray(parsed.tasks)
        ? parsed.tasks
            .filter((t): t is Record<string, unknown> => Boolean(t && typeof t === "object"))
            .map((t) => {
              const tt = str(t.title, 120);
              if (!tt) return null;
              const st: "completed" | "in_progress" | "planned" | "blocked" =
                t.status === "completed" ||
                t.status === "in_progress" ||
                t.status === "planned" ||
                t.status === "blocked"
                  ? t.status
                  : "planned";
              return { title: tt, status: st, tag: optStr(t.tag, 28), note: optStr(t.note, 180) };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 24)
        : [];
      const milestones = Array.isArray(parsed.milestones)
        ? parsed.milestones
            .filter((m): m is Record<string, unknown> => Boolean(m && typeof m === "object"))
            .map((m) => {
              const mt = str(m.title, 100);
              if (!mt) return null;
              const st: "done" | "in_progress" | "pending" | "blocked" =
                m.status === "done" || m.status === "in_progress" || m.status === "pending" || m.status === "blocked"
                  ? m.status
                  : "pending";
              return { title: mt, date: optStr(m.date, 36), status: st, detail: optStr(m.detail, 180) };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 10)
        : undefined;
      const summary = optStr(parsed.summary, 300);
      if (tasks.length === 0 && (!milestones || milestones.length === 0) && !summary) return null;
      return {
        type: "project_brief",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        status: str(parsed.status, 40) || "Active",
        summary,
        completionPct: num(parsed.completionPct),
        milestones: milestones && milestones.length > 0 ? milestones : undefined,
        tasks,
        testingStatus: optStr(parsed.testingStatus, 140),
        deployStatus: optStr(parsed.deployStatus, 140),
        nextActions: Array.isArray(parsed.nextActions)
          ? parsed.nextActions.filter(isStr).map((a) => a.trim().slice(0, 140)).slice(0, 6)
          : undefined,
        sources: cleanSources(parsed.sources),
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies ProjectBriefBlock;
    }

    case "academic_lesson": {
      const title = str(parsed.title, 140);
      const concept = str(parsed.concept, 160);
      if (!title || !Array.isArray(parsed.sections)) return null;
      const sections = parsed.sections
        .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object"))
        .map((s) => ({
          heading: str(s.heading, 100),
          body: str(s.body, 700),
          example: optStr(s.example, 420),
        }))
        .filter((s) => s.heading && s.body)
        .slice(0, 8);
      if (sections.length === 0) return null;
      const flashcards = Array.isArray(parsed.flashcards)
        ? parsed.flashcards
            .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
            .map((c) => ({ front: str(c.front, 200), back: str(c.back, 360) }))
            .filter((c) => c.front && c.back)
            .slice(0, 10)
        : undefined;
      const quiz = Array.isArray(parsed.quiz)
        ? parsed.quiz
            .filter((q): q is Record<string, unknown> => Boolean(q && typeof q === "object"))
            .map((q) => {
              const options = Array.isArray(q.options) ? q.options.filter(isStr).map((o) => o.trim().slice(0, 140)).slice(0, 5) : [];
              const idx = typeof q.answerIndex === "number" && q.answerIndex >= 0 && q.answerIndex < options.length ? Math.floor(q.answerIndex) : 0;
              return {
                question: str(q.question, 220),
                options,
                answerIndex: idx,
                explanation: optStr(q.explanation, 280),
              };
            })
            .filter((q) => q.question && q.options.length >= 2)
            .slice(0, 6)
        : undefined;
      return {
        type: "academic_lesson",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        subject: optStr(parsed.subject, 56),
        concept: concept || title,
        summary: str(parsed.summary, 360),
        sections,
        flashcards: flashcards && flashcards.length > 0 ? flashcards : undefined,
        quiz: quiz && quiz.length > 0 ? quiz : undefined,
        references: cleanSources(parsed.references),
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies AcademicLessonBlock;
    }

    case "finance_brief": {
      const title = str(parsed.title, 140);
      if (!title) return null;
      const categories = Array.isArray(parsed.categories)
        ? parsed.categories
            .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
            .map((c) => {
              const label = str(c.label, 64);
              const amount = num(c.amount);
              if (!label || amount == null || amount < 0) return null;
              return { label, amount, pct: num(c.pct), note: optStr(c.note, 120) };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 16)
        : [];
      const cashflow = Array.isArray(parsed.cashflow)
        ? parsed.cashflow
            .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
            .map((c) => ({ label: str(c.label, 32), income: num(c.income), expense: num(c.expense) }))
            .filter((c) => c.label && (c.income != null || c.expense != null))
            .slice(0, 12)
        : undefined;
      const bills = Array.isArray(parsed.bills)
        ? parsed.bills
            .filter((b): b is Record<string, unknown> => Boolean(b && typeof b === "object"))
            .map((b) => {
              const name = str(b.name, 72);
              const amount = num(b.amount);
              if (!name || amount == null) return null;
              const status: "paid" | "due" | "overdue" | undefined =
                b.status === "paid" || b.status === "due" || b.status === "overdue" ? b.status : undefined;
              return { name, due: optStr(b.due, 40), amount, status };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 12)
        : undefined;
      const summaryMetrics = cleanMetrics(parsed.summaryMetrics);
      if (categories.length === 0 && (!bills || bills.length === 0) && (!cashflow || cashflow.length === 0) && summaryMetrics.length === 0) {
        return null;
      }
      return {
        type: "finance_brief",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        period: optStr(parsed.period, 48),
        dataOrigin: parsed.dataOrigin === "connected" ? "connected" : "user_provided",
        currency: str(parsed.currency, 8) || "Rp",
        summaryMetrics,
        categories,
        cashflow: cashflow && cashflow.length > 0 ? cashflow : undefined,
        bills: bills && bills.length > 0 ? bills : undefined,
        observations: Array.isArray(parsed.observations)
          ? parsed.observations.filter(isStr).map((o) => o.trim().slice(0, 200)).slice(0, 6)
          : undefined,
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies FinanceBriefBlock;
    }

    case "travel_itinerary": {
      const title = str(parsed.title, 140);
      const destination = str(parsed.destination, 96);
      if (!title || !destination) return null;
      const days = Array.isArray(parsed.days)
        ? parsed.days
            .filter((d): d is Record<string, unknown> => Boolean(d && typeof d === "object"))
            .map((d) => ({
              day: str(d.day, 32),
              title: str(d.title, 100),
              items: Array.isArray(d.items)
                ? d.items
                    .filter((i): i is Record<string, unknown> => Boolean(i && typeof i === "object"))
                    .map((i) => ({
                      time: optStr(i.time, 28),
                      title: str(i.title, 110),
                      detail: optStr(i.detail, 220),
                      cost: optStr(i.cost, 40),
                    }))
                    .filter((i) => i.title)
                    .slice(0, 12)
                : [],
            }))
            .filter((d) => d.day && d.items.length > 0)
            .slice(0, 14)
        : [];
      const routeStops = Array.isArray(parsed.routeStops)
        ? parsed.routeStops
            .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object"))
            .map((s) => ({
              name: str(s.name, 72),
              note: optStr(s.note, 140),
              weather: optStr(s.weather, 64),
              eta: optStr(s.eta, 40),
            }))
            .filter((s) => s.name)
            .slice(0, 12)
        : [];
      const summary = optStr(parsed.summary, 300);
      if (days.length === 0 && routeStops.length === 0 && !summary) return null;
      return {
        type: "travel_itinerary",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        destination,
        duration: optStr(parsed.duration, 40),
        summary,
        routeStops,
        days,
        budgetNote: optStr(parsed.budgetNote, 180),
        trafficNote: optStr(parsed.trafficNote, 180),
        notes: Array.isArray(parsed.notes)
          ? parsed.notes.filter(isStr).map((n) => n.trim().slice(0, 160)).slice(0, 6)
          : undefined,
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies TravelItineraryBlock;
    }

    case "diagnostic_report": {
      const title = str(parsed.title, 140);
      const symptom = str(parsed.symptom, 260);
      if (!title || !symptom) return null;
      const causes = Array.isArray(parsed.causes)
        ? parsed.causes
            .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
            .map((c) => {
              const ct = str(c.title, 110);
              if (!ct) return null;
              const conf: "confirmed" | "likely" | "hypothesis" =
                c.confidence === "confirmed" || c.confidence === "likely" ? c.confidence : "hypothesis";
              return {
                title: ct,
                confidence: conf,
                basis: str(c.basis, 200) || "Needs verification",
                detail: optStr(c.detail, 260),
              };
            })
            .filter((x): x is NonNullable<typeof x> => Boolean(x))
            .slice(0, 8)
        : [];
      const steps = Array.isArray(parsed.steps)
        ? parsed.steps
            .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object"))
            .map((s) => {
              const risk: "low" | "medium" | "high" =
                s.risk === "low" || s.risk === "high" ? s.risk : "medium";
              return {
                title: str(s.title, 110),
                risk,
                detail: str(s.detail, 260),
                command: optStr(s.command, 200),
              };
            })
            .filter((s) => s.title && s.detail)
            .slice(0, 10)
        : [];
      const evidence = Array.isArray(parsed.evidence)
        ? parsed.evidence.filter(isStr).map((e) => e.trim().slice(0, 200)).slice(0, 10)
        : [];
      if (causes.length === 0 && steps.length === 0 && evidence.length === 0) return null;
      const severity =
        parsed.severity === "low" || parsed.severity === "medium" || parsed.severity === "high" || parsed.severity === "critical"
          ? parsed.severity
          : "medium";
      return {
        type: "diagnostic_report",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        title,
        symptom,
        severity,
        evidence,
        causes,
        steps,
        checklist: Array.isArray(parsed.checklist)
          ? parsed.checklist
              .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
              .map((c) => ({ label: str(c.label, 160), done: Boolean(c.done) }))
              .filter((c) => c.label)
              .slice(0, 8)
          : undefined,
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies DiagnosticReportBlock;
    }

    case "daily_briefing": {
      const headline = str(parsed.headline, 160);
      if (!headline) return null;
      const agenda = Array.isArray(parsed.agenda)
        ? parsed.agenda
            .filter((a): a is Record<string, unknown> => Boolean(a && typeof a === "object"))
            .map((a) => {
              const priority: "high" | "medium" | "low" | undefined =
                a.priority === "high" || a.priority === "medium" || a.priority === "low" ? a.priority : undefined;
              return {
                time: optStr(a.time, 32),
                title: str(a.title, 120),
                source: optStr(a.source, 40),
                priority,
              };
            })
            .filter((a) => a.title)
            .slice(0, 10)
        : [];
      const reminders = Array.isArray(parsed.reminders)
        ? parsed.reminders
            .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === "object"))
            .map((r) => {
              const priority: "high" | "medium" | "low" | undefined =
                r.priority === "high" || r.priority === "medium" || r.priority === "low" ? r.priority : undefined;
              return {
                title: str(r.title, 120),
                due: optStr(r.due, 40),
                priority,
              };
            })
            .filter((r) => r.title)
            .slice(0, 8)
        : [];
      const projects = Array.isArray(parsed.projects)
        ? parsed.projects
            .filter((p): p is Record<string, unknown> => Boolean(p && typeof p === "object"))
            .map((p) => ({ name: str(p.name, 72), status: str(p.status, 36), next: optStr(p.next, 120) }))
            .filter((p) => p.name)
            .slice(0, 6)
        : undefined;
      return {
        type: "daily_briefing",
        version: num(parsed.version),
        language: langOf(parsed.language),
        eyebrow: optStr(parsed.eyebrow, 48),
        headline,
        dateLabel: optStr(parsed.dateLabel, 48),
        weatherSummary: optStr(parsed.weatherSummary, 160),
        weatherNote: optStr(parsed.weatherNote, 140),
        focusSummary: optStr(parsed.focusSummary, 140),
        agenda,
        reminders,
        projects: projects && projects.length > 0 ? projects : undefined,
        commitments: Array.isArray(parsed.commitments)
          ? parsed.commitments.filter(isStr).map((c) => c.trim().slice(0, 140)).slice(0, 6)
          : undefined,
        nextActions: Array.isArray(parsed.nextActions)
          ? parsed.nextActions.filter(isStr).map((a) => a.trim().slice(0, 140)).slice(0, 5)
          : undefined,
        follow_ups: cleanFollowUps(parsed.follow_ups),
      } satisfies DailyBriefingBlock;
    }

    default:
      return null;
  }
}
