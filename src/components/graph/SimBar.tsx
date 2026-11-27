import * as React from "react";
import { ChevronDown, ChevronUp, Play, RotateCcw, Workflow } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type { CascadeChain } from "@/types/nexus";

export interface SimTelemetry {
  scenario: string;
  matched_count: number;
  model: string;
}

export interface SimResponseState {
  scenario: string;
  model: string;
  friday_response: string;
  preview: boolean;
}

export interface SimBarProps {
  initialQuery?: string | null;
  onInitialQueryConsumed?: () => void;
  onCascadeUpdate: (
    chains: CascadeChain[],
    telemetry: SimTelemetry | null,
  ) => void;
  onClearCascade?: () => void;
  onAuthRequired: () => void;
}

export function SimBar({
  initialQuery,
  onInitialQueryConsumed,
  onCascadeUpdate,
  onClearCascade,
  onAuthRequired,
}: SimBarProps) {
  const [scenario, setScenario] = React.useState(initialQuery ?? "");
  const [isStreaming, setIsStreaming] = React.useState(false);
  const [panelOpen, setPanelOpen] = React.useState(false);
  const [telemetry, setTelemetry] = React.useState<SimTelemetry | null>(null);
  const [chains, setChains] = React.useState<CascadeChain[]>([]);
  const [response, setResponse] = React.useState<SimResponseState | null>(null);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

  const mountedRef = React.useRef(true);
  const inFlightRef = React.useRef(false);
  const lastInitialQueryRef = React.useRef<string | null>(null);
  const onCascadeUpdateRef = React.useRef(onCascadeUpdate);
  const onAuthRequiredRef = React.useRef(onAuthRequired);
  const onInitialQueryConsumedRef = React.useRef(onInitialQueryConsumed);

  React.useEffect(() => {
    onCascadeUpdateRef.current = onCascadeUpdate;
    onAuthRequiredRef.current = onAuthRequired;
    onInitialQueryConsumedRef.current = onInitialQueryConsumed;
  }, [onCascadeUpdate, onAuthRequired, onInitialQueryConsumed]);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const executeSimulation = React.useCallback(async (rawScenario: string) => {
    const trimmed = rawScenario.trim();
    if (!trimmed || inFlightRef.current) {
      return;
    }

    inFlightRef.current = true;
    setIsStreaming(true);
    setPanelOpen(true);
    setErrorMessage(null);
    setTelemetry(null);
    setChains([]);
    setResponse(null);

    let latestTelemetry: SimTelemetry | null = null;

    try {
      await nexusApi.streamSim(trimmed, (event) => {
        if (!mountedRef.current) {
          return;
        }
        if (event.type === "telemetry") {
          latestTelemetry = event.data;
          setTelemetry(event.data);
          onCascadeUpdateRef.current([], event.data);
        } else if (event.type === "cascade") {
          setChains(event.data.chains);
          onCascadeUpdateRef.current(event.data.chains, latestTelemetry);
        } else if (event.type === "response") {
          setResponse(event.data);
        }
      });
    } catch (error) {
      if (!mountedRef.current) {
        return;
      }
      if (error instanceof ApiAuthError) {
        onAuthRequiredRef.current();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Simulation failed",
        );
      }
    } finally {
      inFlightRef.current = false;
      if (mountedRef.current) {
        setIsStreaming(false);
      }
    }
  }, []);

  React.useEffect(() => {
    const trimmed = initialQuery?.trim() ?? "";
    if (!trimmed) {
      lastInitialQueryRef.current = null;
      return;
    }
    if (trimmed === lastInitialQueryRef.current) {
      return;
    }
    lastInitialQueryRef.current = trimmed;
    setScenario(trimmed);
    onInitialQueryConsumedRef.current?.();
    void executeSimulation(trimmed);
  }, [initialQuery, executeSimulation]);

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isStreaming || inFlightRef.current) {
      return;
    }
    void executeSimulation(scenario);
  };

  const handleReset = () => {
    setTelemetry(null);
    setChains([]);
    setResponse(null);
    setErrorMessage(null);
    setPanelOpen(false);
    onCascadeUpdate([], null);
    onClearCascade?.();
  };

  const hasResults =
    telemetry !== null ||
    chains.length > 0 ||
    response !== null ||
    errorMessage !== null ||
    isStreaming;

  return (
    <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-1)]">
      {hasResults && (
        <div className="border-b border-[var(--border-subtle)]">
          <div className="flex items-center justify-between gap-2 px-4 py-2">
            <button
              type="button"
              aria-expanded={panelOpen}
              onClick={() => setPanelOpen((prev) => !prev)}
              className="inline-flex min-w-0 items-center gap-2 text-[13px] font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
            >
              {panelOpen ? (
                <ChevronDown
                  className="size-4 shrink-0 text-[var(--text-secondary)]"
                  strokeWidth={1.5}
                />
              ) : (
                <ChevronUp
                  className="size-4 shrink-0 text-[var(--text-secondary)]"
                  strokeWidth={1.5}
                />
              )}
              <span>Domino Analysis</span>
              {telemetry && (
                <span className="truncate font-mono-tabular text-xs text-[var(--text-secondary)]">
                  · {telemetry.matched_count}{" "}
                  {telemetry.matched_count === 1 ? "link" : "links"} matched ·{" "}
                  {telemetry.model}
                </span>
              )}
              {response?.preview && (
                <Badge variant="warning">LOCAL PREVIEW</Badge>
              )}
            </button>

            <button
              type="button"
              onClick={handleReset}
              aria-label="Clear simulation"
              className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <RotateCcw className="size-3.5" strokeWidth={1.5} />
              <span>Clear</span>
            </button>
          </div>

          {panelOpen && (
            <div className="max-h-56 space-y-3 overflow-y-auto border-t border-[var(--border-subtle)] bg-[var(--bg-base)] px-4 py-3">
              {chains.length > 0 && (
                <div className="space-y-2">
                  {chains.map((item) => (
                    <div
                      key={item.trigger}
                      className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3"
                    >
                      <div className="mb-1.5 font-mono text-xs text-[var(--text-secondary)]">
                        Trigger:{" "}
                        <span className="text-[var(--text-primary)]">
                          {item.trigger}
                        </span>
                      </div>
                      <ol className="space-y-1 font-mono text-xs">
                        {item.chain.map((step) => (
                          <li
                            key={`${item.trigger}-${step.order}-${step.from}-${step.to}`}
                            className="flex flex-wrap items-center justify-between gap-2 text-[var(--text-primary)]"
                          >
                            <span>
                              <span className="text-[var(--accent-signal)]">
                                #{step.order}
                              </span>{" "}
                              {step.from}{" "}
                              <span className="text-[var(--accent-soft)]">
                                --[{step.relation}]--&gt;
                              </span>{" "}
                              {step.to}
                            </span>
                            <span className="font-mono-tabular text-[var(--text-secondary)]">
                              conf {step.confidence} · {step.evidence_count}×
                            </span>
                          </li>
                        ))}
                      </ol>
                    </div>
                  ))}
                </div>
              )}

              {response ? (
                <div className="whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--text-primary)]">
                  {stripEmojis(response.friday_response)}
                </div>
              ) : isStreaming ? (
                <p className="font-mono text-xs text-[var(--text-secondary)]">
                  Tracing causal cascade across friday-sim...
                </p>
              ) : null}

              {errorMessage && (
                <div
                  role="alert"
                  className="rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3 py-2 text-[13px] text-[#fca5a5]"
                >
                  {errorMessage}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-3 px-4 py-3"
      >
        <div
          className={cn(
            "flex size-9 shrink-0 items-center justify-center rounded-lg border transition-colors duration-150",
            isStreaming
              ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)]",
          )}
          aria-hidden="true"
        >
          <Workflow className="size-4" strokeWidth={1.5} />
        </div>

        <input
          type="text"
          value={scenario}
          onChange={(e) => setScenario(e.target.value)}
          placeholder="Run friday-sim what-if cascade (e.g. VPS disk hits 100%)..."
          aria-label="What-if simulation scenario"
          className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3.5 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
        />

        <button
          type="submit"
          disabled={isStreaming || scenario.trim().length === 0}
          className={cn(
            "inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-50",
          )}
        >
          <Play className="size-3.5" strokeWidth={1.5} />
          <span>{isStreaming ? "Running..." : "Run Sim"}</span>
        </button>
      </form>
    </div>
  );
}

export default SimBar;
