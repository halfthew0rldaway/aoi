import * as React from "react";
import { GitCommitHorizontal, Trash2, X } from "lucide-react";

import {
  extractDreamMeta,
  type CausalNodeRaw,
  type DreamEntryCompat,
  type GraphNode3D,
  type HubNodeRaw,
} from "@/components/graph/graph-layout";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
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
}

export function MemoryInspector({
  open,
  node,
  allEdges,
  onClose,
  onRefreshGraph,
  onAuthRequired,
}: MemoryInspectorProps) {
  const [cause, setCause] = React.useState("");
  const [relation, setRelation] = React.useState("triggers");
  const [effect, setEffect] = React.useState("");
  const [confidence, setConfidence] = React.useState("0.85");
  const [forgetting, setForgetting] = React.useState(false);
  const [linking, setLinking] = React.useState(false);
  const [feedback, setFeedback] = React.useState<string | null>(null);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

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
        <div className="border-b border-white/[0.08] pb-4 text-xs text-[#8e8e93]">
          Select any node in the constellation to inspect rule provenance,
          causal confidence, skill metadata, or dream consolidation notes.
        </div>
      );
    }

    if (node.kind === "rule") {
      const rule = node.raw as MemoryRule;
      return (
        <section
          aria-label="Rule details"
          className="space-y-3 border-b border-white/[0.08] pb-4"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="rounded border border-white/[0.16] bg-[#141419] px-1.5 py-0.5 font-mono text-[10px] uppercase text-[#ededec]">
              {rule.category}
            </span>
            <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
              rule #{rule.id}
            </span>
          </div>

          <p className="text-xs leading-relaxed text-[#ededec]">
            {rule.lesson}
          </p>

          <div className="font-mono-tabular text-[11px] text-[#52525b]">
            Recorded {rule.timestamp || "—"}
          </div>

          <button
            type="button"
            disabled={forgetting}
            onClick={() => void handleForgetRule(rule)}
            className="inline-flex w-full items-center justify-center gap-2 rounded border border-white/[0.16] bg-[#141419] px-3 py-1.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-[#dc2626] hover:text-[#dc2626] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Trash2 className="size-3.5" />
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
          className="space-y-3 border-b border-white/[0.08] pb-4"
        >
          <div>
            <span className="font-mono text-[11px] text-[#8e8e93]">
              Causal Entity
            </span>
            <h3 className="mt-0.5 break-words font-mono text-xs font-medium text-[#ededec]">
              {node.label}
            </h3>
          </div>

          {connectedEdges.length === 0 ? (
            <p className="text-xs text-[#8e8e93]">No causal edges linked.</p>
          ) : (
            <ul className="space-y-2">
              {connectedEdges.map((edge, idx) => (
                <li
                  key={`${edge.id}-${edge.cause}-${edge.effect}-${idx}`}
                  className="rounded border border-white/[0.08] bg-[#09090b] p-2.5 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 font-mono text-[11px] text-[#ededec]">
                      <span className="break-words">{edge.cause}</span>{" "}
                      <span className="text-[#2b7fff]">--[{edge.relation}]--&gt;</span>{" "}
                      <span className="break-words">{edge.effect}</span>
                    </div>
                  </div>
                  <div className="mt-1.5 flex items-center justify-between gap-2 font-mono-tabular text-[11px] text-[#8e8e93]">
                    <span>
                      conf {edge.confidence.toFixed(2)} · {edge.evidence_count}×
                      evidence
                    </span>
                    <button
                      type="button"
                      onClick={() => prefillEdge(edge)}
                      className="text-[10px] text-[#60a5fa] hover:text-[#ededec]"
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
          className="space-y-2 border-b border-white/[0.08] pb-4"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-xs font-medium text-[#ededec]">
              {skill.name}
            </span>
            <span className="font-mono text-[11px] text-[#8e8e93]">
              {skill.slug}
            </span>
          </div>
          <p className="text-xs leading-relaxed text-[#8e8e93]">
            {skill.description || "No skill description available."}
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
          className="space-y-3 border-b border-white/[0.08] pb-4"
        >
          <div>
            <span className="font-mono text-[11px] text-[#8e8e93]">
              Domain Cluster Hub
            </span>
            <h3 className="mt-0.5 text-xs font-medium text-[#ededec]">
              {node.label}
            </h3>
            <p className="mt-1 font-mono-tabular text-[11px] text-[#8e8e93]">
              {hub?.degree ?? members.length} linked nodes
            </p>
          </div>
          {members.length > 0 && (
            <ul className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
              {members.map((label, idx) => (
                <li
                  key={`${label}-${idx}`}
                  className="rounded border border-white/[0.08] bg-[#09090b] px-2.5 py-1.5 font-mono text-[11px] text-[#ededec]"
                >
                  {label}
                </li>
              ))}
            </ul>
          )}
        </section>
      );
    }

    const dream = node.raw as DreamEntryCompat;
    const { date, summary } = extractDreamMeta(dream);
    return (
      <section
        aria-label="Dream entry details"
        className="space-y-2 border-b border-white/[0.08] pb-4"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-[#ededec]">
            {dream.title}
          </span>
          {date && (
            <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
              {date}
            </span>
          )}
        </div>
        <p className="whitespace-pre-wrap text-xs leading-relaxed text-[#8e8e93]">
          {summary || "No summary recorded."}
        </p>
      </section>
    );
  };

  return (
    <aside
      aria-label="Memory inspector"
      className={cn(
        "absolute inset-y-0 right-0 z-30 flex w-full max-w-full flex-col border-l border-white/[0.08] bg-[#0e0e12] text-[#ededec] md:static md:w-[340px] md:shrink-0",
      )}
    >
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-white/[0.08] px-4">
        <div className="flex min-w-0 items-center gap-2">
          <span className="rounded border border-white/[0.08] bg-[#141419] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[#8e8e93]">
            {node ? node.kind : "causal"}
          </span>
          <h2 className="truncate text-xs font-medium text-[#ededec]">
            Memory Inspector
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close memory inspector"
          className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] bg-[#09090b] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
        >
          <X className="size-3.5" />
        </button>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {renderNodeBody()}

        <section aria-label="Link or reinforce causal edge" className="space-y-3">
          <div className="flex items-center gap-1.5 text-xs font-medium text-[#ededec]">
            <GitCommitHorizontal className="size-3.5 text-[#8e8e93]" />
            <span>Link / Reinforce Causal Edge</span>
          </div>

          <form onSubmit={(e) => void handleLinkSubmit(e)} className="space-y-2.5">
            <div>
              <label
                htmlFor="link-cause"
                className="mb-1 block text-[11px] text-[#8e8e93]"
              >
                Cause
              </label>
              <input
                id="link-cause"
                type="text"
                value={cause}
                onChange={(e) => setCause(e.target.value)}
                placeholder="e.g. vps_disk_full"
                className="w-full rounded border border-white/[0.16] bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label
                  htmlFor="link-relation"
                  className="mb-1 block text-[11px] text-[#8e8e93]"
                >
                  Relation
                </label>
                <input
                  id="link-relation"
                  type="text"
                  value={relation}
                  onChange={(e) => setRelation(e.target.value)}
                  placeholder="triggers"
                  className="w-full rounded border border-white/[0.16] bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="link-confidence"
                  className="mb-1 block text-[11px] text-[#8e8e93]"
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
                  className="w-full rounded border border-white/[0.16] bg-[#09090b] px-2.5 py-1.5 font-mono-tabular text-xs text-[#ededec] focus:border-[#2b7fff] focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="link-effect"
                className="mb-1 block text-[11px] text-[#8e8e93]"
              >
                Effect
              </label>
              <input
                id="link-effect"
                type="text"
                value={effect}
                onChange={(e) => setEffect(e.target.value)}
                placeholder="e.g. pocketdock_sync_halt"
                className="w-full rounded border border-white/[0.16] bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={linking}
              className="inline-flex w-full items-center justify-center rounded border border-white/[0.16] bg-[#141419] px-3 py-1.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-[#2b7fff] hover:text-[#ededec] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {linking ? "Linking..." : "Link Edge"}
            </button>
          </form>
        </section>

        {feedback && (
          <div
            role="status"
            className="rounded border border-white/[0.16] bg-[#09090b] px-3 py-2 font-mono text-[11px] text-[#ededec]"
          >
            {feedback}
          </div>
        )}

        {errorMessage && (
          <div
            role="alert"
            className="rounded border border-[#dc2626]/40 bg-[#09090b] px-3 py-2 text-xs text-[#dc2626]"
          >
            {errorMessage}
          </div>
        )}
      </div>
    </aside>
  );
}

export default MemoryInspector;
