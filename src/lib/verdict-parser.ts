export type VerdictTaskDraft = {
  title: string;
  notes: string;
  priorityWeight: number;
};

const MAX_TASKS = 8;
const MAX_TITLE_LENGTH = 100;
const ACTION_LINE_RE = /^\s*(?:\d+[.)]|[-*+])\s+(?:\[[ xX]\]\s*)?(.+)$/;

function stripMarkdownWrappers(text: string): string {
  return text
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*/g, "")
    .replace(/`/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function truncateTitle(fullText: string): { title: string; notes: string } {
  if (fullText.length <= MAX_TITLE_LENGTH) {
    return { title: fullText, notes: "" };
  }

  const limit = MAX_TITLE_LENGTH - 3;
  const slice = fullText.slice(0, limit);
  const lastSpace = slice.lastIndexOf(" ");
  const cutoff = lastSpace >= 60 ? lastSpace : limit;

  return {
    title: `${fullText.slice(0, cutoff).trimEnd()}...`,
    notes: fullText,
  };
}

export function extractVerdictTasks(verdictMarkdown: string): VerdictTaskDraft[] {
  if (!verdictMarkdown) {
    return [];
  }

  const seen = new Set<string>();
  const tasks: VerdictTaskDraft[] = [];

  for (const rawLine of verdictMarkdown.split(/\r?\n/)) {
    const match = ACTION_LINE_RE.exec(rawLine);
    if (!match) {
      continue;
    }

    const cleaned = stripMarkdownWrappers(match[1]);
    if (!cleaned) {
      continue;
    }

    const dedupeKey = cleaned.toLowerCase();
    if (seen.has(dedupeKey)) {
      continue;
    }
    seen.add(dedupeKey);

    const { title, notes } = truncateTitle(cleaned);
    tasks.push({
      title,
      notes,
      priorityWeight: 2,
    });

    if (tasks.length >= MAX_TASKS) {
      break;
    }
  }

  return tasks;
}
