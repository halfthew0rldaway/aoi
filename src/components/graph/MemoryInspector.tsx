import * as React from "react";
import { GitCommitHorizontal, MessageSquare, Trash2, X } from "lucide-react";

import {
  extractDreamMeta,
  type CausalNodeRaw,
  type DreamEntryCompat,
  type GraphNode3D,
  type HubNodeRaw,
} from "@/components/graph/graph-layout";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { formatShortTimestamp, humanizeSlug, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  BrainNoteItem,
  CanonicalIntelNode,
  CausalEdge,
  MemoryRule,
  SkillSummary,
} from "@/types/nexus";

export interface MemoryInspectorProps {
  open: boolean;
  node: GraphNode3D | null;
  allEdges: CausalEdge[];
  onClose: () => void;
  onRefreshGraph: () => void | Promise<void>;
  onAuthRequired: () => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
}

export function MemoryInspector({
  open,
  node,
  allEdges,
  onClose,
  onRefreshGraph,
  onAuthRequired,
  onAskFriday,
}: MemoryInspectorProps) {
  const [cause, setCause] = React.useState("");
  const [relation, setRelation] = React.useState("triggers");
  const [effect, setEffect] = React.useState("");
  const [confidence, setConfidence] = React.useState("0.85");
  const [forgetting, setForgetting] = React.useState(false);
  const [linking, setLinking] = React.useState(false);
  const [feedback, setFeedback] = React.useState<string | null>(null);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [resolvedNote, setResolvedNote] = React.useState<BrainNoteItem | null>(null);
  const [noteLoading, setNoteLoading] = React.useState(false);
  const [noteLoadError, setNoteLoadError] = React.useState<string | null>(null);
  const [resolvedIntelNode, setResolvedIntelNode] = React.useState<CanonicalIntelNode | null>(null);
  const [intelLoading, setIntelLoading] = React.useState(false);
  const [intelLoadError, setIntelLoadError] = React.useState<string | null>(null);

  const selectedId = node?.id ?? null;
  const mountedRef = React.useRef(true);
  const selectedIdRef = React.useRef<string | null>(selectedId);
  const prevNonNullNodeIdRef = React.useRef<string | null>(node?.id ?? null);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  React.useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  React.useEffect(() => {
    if (!open) {
      setFeedback(null);
      setErrorMessage(null);
      setForgetting(false);
      prevNonNullNodeIdRef.current = null;
    }
  }, [open]);

  React.useEffect(() => {
    if (!open || node?.kind !== "note") {
      setResolvedNote(null);
      setNoteLoading(false);
      setNoteLoadError(null);
      return;
    }

    const summary = node.raw as BrainNoteItem;
    if (typeof summary.content === "string" && summary.content.length > 0) {
      setResolvedNote(summary);
      setNoteLoading(false);
      setNoteLoadError(null);
      return;
    }

    const controller = new AbortController();
    setResolvedNote(null);
    setNoteLoading(true);
    setNoteLoadError(null);
    void nexusApi
      .fetchBrainNote(summary.id, controller.signal)
      .then((response) => {
        if (mountedRef.current && selectedIdRef.current === node.id) {
          setResolvedNote(response.note);
        }
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || !mountedRef.current) return;
        if (error instanceof ApiAuthError) onAuthRequired();
        setNoteLoadError(error instanceof Error ? error.message : "Could not load note content.");
      })
      .finally(() => {
        if (!controller.signal.aborted && mountedRef.current) setNoteLoading(false);
      });

    return () => controller.abort();
  }, [node, onAuthRequired, open]);

  React.useEffect(() => {
    if (!open || node?.kind !== "rule") {
      setResolvedIntelNode(null);
      setIntelLoading(false);
      setIntelLoadError(null);
      return;
    }
    const rule = node.raw as MemoryRule & { canonical?: CanonicalIntelNode };
    const summary = rule.canonical;
    if (!summary) {
      setResolvedIntelNode(null);
      setIntelLoading(false);
      setIntelLoadError(null);
      return;
    }
    if (resolvedIntelNode?.id === summary.id) {
      setIntelLoading(false);
      return;
    }

    const controller = new AbortController();
    setResolvedIntelNode(null);
    setIntelLoading(true);
    setIntelLoadError(null);
    void nexusApi
      .fetchIntelNodeDetail(summary.id, controller.signal)
      .then((response) => {
        if (mountedRef.current && selectedIdRef.current === node.id) {
          setResolvedIntelNode(response.node);
        }
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || !mountedRef.current) return;
        if (error instanceof ApiAuthError) onAuthRequired();
        setIntelLoadError(error instanceof Error ? error.message : "Could not load intel details.");
      })
      .finally(() => {
        if (!controller.signal.aborted && mountedRef.current) setIntelLoading(false);
      });
    return () => controller.abort();
  }, [node, onAuthRequired, open]);

  React.useEffect(() => {
    if (!node) {
      return;
    }
    if (node.id !== prevNonNullNodeIdRef.current) {
      setFeedback(null);
      setErrorMessage(null);
      setForgetting(false);
      prevNonNullNodeIdRef.current = node.id;
    }
    if (node.kind === "causal") {
      setCause(node.label);
      const raw = node.raw as CausalNodeRaw | undefined;
      const primary = raw?.outgoing?.[0] ?? raw?.incoming?.[0];
      if (primary) {
        setRelation(primary.relation);
        setEffect(primary.effect === node.label ? "" : primary.effect);
        setConfidence(primary.confidence.toFixed(2));
      } else {
        setRelation("triggers");
        setEffect("");
        setConfidence("0.85");
      }
    }
  }, [node]);

  React.useEffect(() => {
    if (!open) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const prefillEdge = (edge: CausalEdge) => {
    setCause(edge.cause);
    setRelation(edge.relation);
    setEffect(edge.effect);
    setConfidence(edge.confidence.toFixed(2));
    setFeedback(null);
    setErrorMessage(null);
  };

  const handleForgetRule = async (rule: MemoryRule) => {
    const query = rule.lesson.trim() || rule.category.trim();
    if (!query || forgetting) {
      return;
    }
    const targetNodeId = selectedId;
    setForgetting(true);
    setErrorMessage(null);
    setFeedback(null);

    try {
      const result = await nexusApi.forgetRule(query);
      if (!mountedRef.current || selectedIdRef.current !== targetNodeId) {
        return;
      }
      setFeedback(
        `Removed ${result.removed} ${result.removed === 1 ? "rule" : "rules"}`,
      );
      await onRefreshGraph();
    } catch (error) {
      if (!mountedRef.current || selectedIdRef.current !== targetNodeId) {
        return;
      }
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Failed to forget rule",
        );
      }
    } finally {
      if (
        mountedRef.current &&
        (selectedIdRef.current === targetNodeId || selectedIdRef.current === null)
      ) {
        setForgetting(false);
      }
    }
  };

  const handleLinkSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedCause = cause.trim();
    const trimmedRelation = relation.trim();
    const trimmedEffect = effect.trim();
    const parsedConf = Number.parseFloat(confidence);

    if (!trimmedCause || !trimmedRelation || !trimmedEffect) {
      setErrorMessage("Cause, relation, and effect are required.");
      return;
    }
    if (!Number.isFinite(parsedConf) || parsedConf < 0 || parsedConf > 1) {
      setErrorMessage("Confidence must be between 0.0 and 1.0.");
      return;
    }

    setLinking(true);
    setErrorMessage(null);
    setFeedback(null);

    try {
      const res = await nexusApi.linkEdge(
        trimmedCause,
        trimmedRelation,
        trimmedEffect,
        parsedConf,
      );
      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        `Linked ${res.edge.cause} → ${res.edge.effect} (${res.edge.evidence_count}× evidence)`,
      );
      await onRefreshGraph();
    } catch (error) {
      if (!mountedRef.current) {
        return;
      }
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Failed to link causal edge",
        );
      }
    } finally {
      if (mountedRef.current) {
        setLinking(false);
      }
    }
  };

  const renderNodeBody = () => {
    if (!node) {
      return (
        <div className="border-b border-[var(--border-subtle)] pb-4 text-[13px] leading-relaxed text-[var(--text-secondary)]">
          Select any node in the graph to inspect rule provenance, causal
          confidence, skill metadata, or dream consolidation notes.
        </div>
      );
    }

    if (node.kind === "rule") {
      const rule = node.raw as MemoryRule & { canonical?: CanonicalIntelNode };
      const canonSummary = rule.canonical;
      const canon =
        resolvedIntelNode?.id === canonSummary?.id ? resolvedIntelNode : canonSummary;

      if (canon) {
        return (
          <section
            aria-label="Canonical intel node details"
            className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge
                  variant={
                    canon.status === "verified"
                      ? "success"
                      : canon.status === "contested"
                        ? "warning"
                        : "info"
                  }
                >
                  {canon.status}
                </Badge>
                <Badge variant="neutral">{humanizeSlug(canon.category)}</Badge>
              </div>
              <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
                conf {Math.round(canon.confidence * 100)}% · {canon.corroboration_count}× src
              </span>
            </div>

            <h3 className="break-words text-sm font-medium leading-snug text-[var(--text-primary)]">
              {stripEmojis(canon.title)}
            </h3>

            <p className="break-words text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {stripEmojis(canon.summary)}
            </p>
            {onAskFriday && (
              <button type="button" className="text-xs font-medium text-[var(--accent-soft)] hover:underline"
                onClick={() => onAskFriday("Apakah informasi ini masih valid?", {
                  kind: "knowledge", source_id: String(canon.id), label: canon.title,
                })}>
                Ask Friday
              </button>
            )}
            {intelLoading && (
              <p role="status" className="text-xs text-[var(--text-secondary)]">
                Loading source details…
              </p>
            )}
            {intelLoadError && (
              <p role="status" className="text-xs text-[#fca5a5]">
                {intelLoadError}
              </p>
            )}

            {canon.personal_relevance && (
              <div className="break-words rounded-lg border border-[var(--accent-signal)]/30 bg-[var(--accent-signal)]/10 p-2.5 text-xs text-[var(--accent-soft)]">
                Personal Relevance: {canon.personal_relevance}
              </div>
            )}

            <div className="space-y-0.5 break-words font-mono-tabular text-[11px] text-[var(--text-muted)]">
              <div>First seen: {canon.first_seen}</div>
              <div>Last updated: {canon.last_updated}</div>
              {canon.ttl_expires_at && <div>TTL: {canon.ttl_expires_at}</div>}
              <div className="break-all">Topic key: {canon.topic_key}</div>
            </div>

            {canon.key_facts.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Key Facts Timeline
                </h4>
                <ul className="space-y-1.5">
                  {canon.key_facts.map((kf, i) => (
                    <li
                      key={i}
                      className="break-words rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2 text-xs leading-relaxed text-[var(--text-secondary)]"
                    >
                      <span className="mr-1.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                        [{kf.date || "—"}]
                      </span>
                      <span>{kf.fact}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {canon.sources.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Sources &amp; Crawl Metadata
                </h4>
                <ul className="space-y-1.5">
                  {canon.sources.map((src, i) => (
                    <li
                      key={`${src.url}-${i}`}
                      className="min-w-0 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2 text-xs"
                    >
                      <a
                        href={src.url}
                        target="_blank"
                        rel="noreferrer"
                        className="block break-words font-medium text-[var(--accent-soft)] hover:underline"
                      >
                        {src.domain} — {src.title}
                      </a>
                      <span className="block break-words font-mono-tabular text-[10px] text-[var(--text-muted)]">
                        published {src.published_at} · crawled {src.crawled_at}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="flex flex-wrap gap-1.5 pt-1">
              {(
                [
                  {
                    status: "verified" as const,
                    label: "Verify",
                    cls: "border-[var(--status-success)]/40 bg-[var(--status-success)]/10 text-[#86efac]",
                  },
                  {
                    status: "contested" as const,
                    label: "Contest",
                    cls: "border-[var(--status-warning)]/40 bg-[var(--status-warning)]/10 text-[#fcd34d]",
                  },
                  {
                    status: "archived" as const,
                    label: "Archive",
                    cls: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-muted)] hover:text-[#fca5a5]",
                  },
                ]
              ).map((act) => (
                <button
                  key={act.status}
                  type="button"
                  onClick={async () => {
                    setErrorMessage(null);
                    setFeedback(null);
                    try {
                      await nexusApi.updateIntelNodeStatus(canon.id, act.status);
                      await onRefreshGraph();
                      if (mountedRef.current) {
                        setFeedback(`Marked as ${act.status}.`);
                      }
                    } catch (err) {
                      if (err instanceof ApiAuthError) {
                        onAuthRequired();
                      } else if (mountedRef.current) {
                        setErrorMessage(
                          err instanceof Error
                            ? err.message
                            : `Failed to mark node ${act.status}.`,
                        );
                      }
                    }
                  }}
                  className={cn(
                    "min-w-[74px] flex-1 rounded-lg border px-2 py-1.5 text-xs font-medium",
                    act.cls,
                  )}
                >
                  {act.label}
                </button>
              ))}
            </div>
          </section>
        );
      }

      return (
        <section
          aria-label="Rule details"
          className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
        >
          <div className="flex items-center justify-between gap-2">
            <Badge variant="info">{humanizeSlug(rule.category)}</Badge>
            <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
              rule #{rule.id}
            </span>
          </div>

          <p className="text-[13px] leading-relaxed text-[var(--text-primary)]">
            {stripEmojis(rule.lesson)}
          </p>

          <div className="font-mono-tabular text-xs text-[var(--text-muted)]">
            Recorded {rule.timestamp ? formatShortTimestamp(rule.timestamp) : "—"}
          </div>

          <button
            type="button"
            disabled={forgetting}
            onClick={() => void handleForgetRule(rule)}
            className="inline-flex h-9 w-full items-center justify-center gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--status-danger)] hover:text-[#f87171] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Trash2 className="size-4" strokeWidth={1.5} />
            <span>{forgetting ? "Forgetting..." : "Forget Rule"}</span>
          </button>
        </section>
      );
    }

    if (node.kind === "causal") {
      const raw = node.raw as CausalNodeRaw | undefined;
      const connectedEdges = raw
        ? [...raw.outgoing, ...raw.incoming]
        : allEdges.filter(
            (e) => e.cause === node.label || e.effect === node.label,
          );

      return (
        <section
          aria-label="Causal node details"
          className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
        >
          <div>
            <span className="text-xs text-[var(--text-secondary)]">
              Causal Entity
            </span>
            <h3 className="mt-0.5 break-words font-mono text-[13px] font-medium text-[var(--text-primary)]">
              {stripEmojis(node.label)}
            </h3>
          </div>

          {connectedEdges.length === 0 ? (
            <p className="text-[13px] text-[var(--text-secondary)]">
              No causal edges linked.
            </p>
          ) : (
            <ul className="space-y-2">
              {connectedEdges.map((edge, idx) => (
                <li
                  key={`${edge.id}-${edge.cause}-${edge.effect}-${idx}`}
                  className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs"
                >
                  <div className="font-mono text-xs text-[var(--text-primary)]">
                    <span className="break-words">{edge.cause}</span>{" "}
                    <span className="text-[var(--accent-soft)]">
                      --[{edge.relation}]--&gt;
                    </span>{" "}
                    <span className="break-words">{edge.effect}</span>
                  </div>
                  <div className="mt-2 flex items-center justify-between gap-2 font-mono-tabular text-xs text-[var(--text-secondary)]">
                    <span>
                      conf {edge.confidence.toFixed(2)} · {edge.evidence_count}×
                      evidence
                    </span>
                    <button
                      type="button"
                      onClick={() => prefillEdge(edge)}
                      className="font-sans text-xs font-medium text-[var(--accent-soft)] hover:text-[var(--text-primary)]"
                    >
                      Load
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      );
    }

    if (node.kind === "skill") {
      const skill = node.raw as SkillSummary;
      return (
        <section
          aria-label="Skill details"
          className="space-y-2 border-b border-[var(--border-subtle)] pb-4"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[13px] font-medium text-[var(--text-primary)]">
              {stripEmojis(skill.name)}
            </span>
            <span className="font-mono text-xs text-[var(--text-secondary)]">
              {skill.slug}
            </span>
          </div>
          <p className="text-[13px] leading-relaxed text-[var(--text-secondary)]">
            {stripEmojis(skill.description || "") ||
              "No skill description available."}
          </p>
        </section>
      );
    }

    if (node.kind === "hub") {
      const hub = node.raw as HubNodeRaw | undefined;
      const members = hub?.connected ?? [];
      return (
        <section
          aria-label="Domain hub details"
          className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
        >
          <div>
            <span className="text-xs text-[var(--text-secondary)]">
              Domain Cluster Hub
            </span>
            <h3 className="mt-0.5 text-sm font-medium text-[var(--text-primary)]">
              {stripEmojis(node.label)}
            </h3>
            <p className="mt-1 font-mono-tabular text-xs text-[var(--text-secondary)]">
              {hub?.degree ?? members.length} linked nodes
            </p>
          </div>
          {members.length > 0 && (
            <ul className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
              {members.map((label, idx) => (
                <li
                  key={`${label}-${idx}`}
                  className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 font-mono text-xs text-[var(--text-primary)]"
                >
                  {stripEmojis(label)}
                </li>
              ))}
            </ul>
          )}
        </section>
      );
    }

    if (node.kind === "note") {
      const noteSummary = node.raw as BrainNoteItem;
      const note = resolvedNote?.id === noteSummary.id ? resolvedNote : noteSummary;
      return (
        <section
          aria-label="Second Brain note details"
          className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="accent">{note.folder_label}</Badge>
              <Badge variant="neutral">{note.source_type}</Badge>
            </div>
            <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
              {note.word_count} words · {note.updated_at}
            </span>
          </div>

          <h3 className="break-words text-sm font-medium text-[var(--text-primary)]">
            {stripEmojis(note.title)}
          </h3>

          {note.tags.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {note.tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent-soft)]"
                >
                  #{tag}
                </span>
              ))}
            </div>
          )}

          <p className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs leading-relaxed text-[var(--text-secondary)]">
            {noteLoading ? "Loading note content…" : note.content || note.excerpt || "Note content is unavailable."}
          </p>
          {noteLoadError && (
            <p role="status" className="text-xs text-[#fca5a5]">
              {noteLoadError}
            </p>
          )}

          <div className="flex flex-wrap gap-2">
            {onAskFriday && (
              <button
                type="button"
                onClick={() =>
                  onAskFriday(
                    "Bantu saya memahami dan merangkum catatan ini.",
                    { kind: "note", source_id: String(note.id), label: note.title },
                  )
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
              >
                <MessageSquare className="size-3.5" strokeWidth={1.5} />
                <span>Ask Friday</span>
              </button>
            )}
            <button
              type="button"
              onClick={async () => {
                try {
                  await nexusApi.deleteBrainNote(note.id);
                  onClose();
                  await onRefreshGraph();
                } catch (err) {
                  if (err instanceof ApiAuthError) onAuthRequired();
                }
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-xs text-[#fca5a5] hover:border-[var(--status-danger)]"
            >
              <Trash2 className="size-3.5" strokeWidth={1.5} />
              <span>Remove Note</span>
            </button>
          </div>
        </section>
      );
    }

    const dream = node.raw as DreamEntryCompat;
    const { date, summary } = extractDreamMeta(dream);
    return (
      <section
        aria-label="Dream entry details"
        className="space-y-2 border-b border-[var(--border-subtle)] pb-4"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-[13px] font-medium text-[var(--text-primary)]">
            {stripEmojis(dream.title)}
          </span>
          {date && (
            <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
              {date}
            </span>
          )}
        </div>
        <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--text-secondary)]">
          {stripEmojis(summary || "") || "No summary recorded."}
        </p>
      </section>
    );
  };

  return (
    <aside
      aria-label="Memory inspector"
      className={cn(
        "absolute inset-y-0 right-0 z-30 flex w-full max-w-full min-w-0 flex-col overflow-hidden border-l border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-primary)] sm:w-[min(380px,100%)] lg:static lg:w-[clamp(300px,30vw,390px)] lg:shrink-0",
      )}
    >
      <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
        <div className="flex min-w-0 items-center gap-2">
          <Badge variant="neutral">
            {node ? humanizeSlug(node.kind) : "Causal"}
          </Badge>
          <h2 className="truncate text-[13px] font-medium text-[var(--text-primary)]">
            Memory Inspector
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close memory inspector"
          className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
        >
          <X className="size-4" strokeWidth={1.5} />
        </button>
      </div>

      <ScrollArea className="min-h-0 flex-1">
        <div className="min-w-0 max-w-full space-y-4 p-4">
          {renderNodeBody()}

          <section
            aria-label="Link or reinforce causal edge"
            className="space-y-3"
          >
            <div className="flex items-center gap-2 text-[13px] font-medium text-[var(--text-primary)]">
              <GitCommitHorizontal
                className="size-4 text-[var(--text-secondary)]"
                strokeWidth={1.5}
              />
              <span>Link / Reinforce Causal Edge</span>
            </div>

            <form
              onSubmit={(e) => void handleLinkSubmit(e)}
              className="space-y-3"
            >
              <div>
                <label
                  htmlFor="link-cause"
                  className="mb-1 block text-xs text-[var(--text-secondary)]"
                >
                  Cause
                </label>
                <input
                  id="link-cause"
                  type="text"
                  value={cause}
                  onChange={(e) => setCause(e.target.value)}
                  placeholder="e.g. vps_disk_full"
                  className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <div className="min-w-0">
                  <label
                    htmlFor="link-relation"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    Relation
                  </label>
                  <input
                    id="link-relation"
                    type="text"
                    value={relation}
                    onChange={(e) => setRelation(e.target.value)}
                    placeholder="triggers"
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>

                <div className="min-w-0">
                  <label
                    htmlFor="link-confidence"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    Confidence
                  </label>
                  <input
                    id="link-confidence"
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    value={confidence}
                    onChange={(e) => setConfidence(e.target.value)}
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono-tabular text-[13px] text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="link-effect"
                  className="mb-1 block text-xs text-[var(--text-secondary)]"
                >
                  Effect
                </label>
                <input
                  id="link-effect"
                  type="text"
                  value={effect}
                  onChange={(e) => setEffect(e.target.value)}
                  placeholder="e.g. pocketdock_sync_halt"
                  className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={linking}
                className="inline-flex h-9 w-full items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {linking ? "Linking..." : "Link Edge"}
              </button>
            </form>
          </section>

          {feedback && (
            <div
              role="status"
              className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 font-mono text-xs text-[var(--text-primary)]"
            >
              {feedback}
            </div>
          )}

          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3 py-2 text-[13px] text-[#fca5a5]"
            >
              {errorMessage}
            </div>
          )}
        </div>
      </ScrollArea>
    </aside>
  );
}

export default MemoryInspector;
