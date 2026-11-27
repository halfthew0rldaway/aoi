import * as React from "react";
import { ChevronDown, ChevronUp, Play, RotateCcw } from "lucide-react";

import { OrbShaping } from "@/components/ui/thinking-orb";
import { ApiAuthError, nexusApi } from "@/lib/api";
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
    <div className="shrink-0 border-t border-white/[0.08] bg-[#0e0e12]">
      {hasResults && (
        <div className="border-b border-white/[0.08]">
          <div className="flex items-center justify-between gap-2 px-4 py-1.5">
            <button
              type="button"
              aria-expanded={panelOpen}
              onClick={() => setPanelOpen((prev) => !prev)}
              className="inline-flex items-center gap-2 text-xs font-medium text-[#ededec] hover:text-[#60a5fa]"
            >
              {panelOpen ? (
                <ChevronDown className="size-3.5 text-[#8e8e93]" />
              ) : (
                <ChevronUp className="size-3.5 text-[#8e8e93]" />
              )}
              <span>Domino Analysis</span>
              {telemetry && (
                <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
                  · {telemetry.matched_count}{" "}
                  {telemetry.matched_count === 1 ? "link" : "links"} matched ·{" "}
                  {telemetry.model}
                </span>
              )}
              {response?.preview && (
                <span className="rounded border border-white/[0.16] bg-[#141419] px-1.5 py-0.5 font-mono text-[10px] text-[#8e8e93]">
                  LOCAL PREVIEW
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={handleReset}
              aria-label="Clear simulation"
              className="inline-flex items-center gap-1 rounded border border-white/[0.08] px-2 py-0.5 font-mono text-[10px] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
            >
              <RotateCcw className="size-3" />
              <span>Clear</span>
            </button>
          </div>

          {panelOpen && (
            <div className="max-h-56 space-y-3 overflow-y-auto border-t border-white/[0.08] bg-[#09090b] px-4 py-3">
              {chains.length > 0 && (
                <div className="space-y-2">
                  {chains.map((item) => (
                    <div
                      key={item.trigger}
                      className="rounded border border-white/[0.08] bg-[#0e0e12] p-2.5"
                    >
                      <div className="mb-1.5 font-mono text-[11px] text-[#8e8e93]">
                        Trigger:{" "}
                        <span className="text-[#ededec]">{item.trigger}</span>
                      </div>
                      <ol className="space-y-1 font-mono text-[11px]">
                        {item.chain.map((step) => (
                          <li
                            key={`${item.trigger}-${step.order}-${step.from}-${step.to}`}
                            className="flex flex-wrap items-center justify-between gap-2 text-[#ededec]"
                          >
                            <span>
                              <span className="text-[#2b7fff]">
                                #{step.order}
                              </span>{" "}
                              {step.from}{" "}
                              <span className="text-[#60a5fa]">
                                --[{step.relation}]--&gt;
                              </span>{" "}
                              {step.to}
                            </span>
                            <span className="font-mono-tabular text-[#8e8e93]">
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
                <div className="whitespace-pre-wrap text-xs leading-relaxed text-[#ededec]">
                  {response.friday_response}
                </div>
              ) : isStreaming ? (
                <p className="font-mono text-xs text-[#8e8e93]">
                  Tracing causal cascade across friday-sim...
                </p>
              ) : null}

              {errorMessage && (
                <div
                  role="alert"
                  className="rounded border border-[#dc2626]/40 bg-[#0e0e12] px-3 py-2 text-xs text-[#dc2626]"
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
        className="flex items-center gap-3 px-4 py-2.5"
      >
        <div className="shrink-0">
          <OrbShaping
            size={44}
            surface="dark"
            speed={isStreaming ? 1.8 : 0.75}
            playback="play"
            caption="friday-sim"
          />
        </div>

        <input
          type="text"
          value={scenario}
          onChange={(e) => setScenario(e.target.value)}
          placeholder="Run friday-sim what-if cascade (e.g. VPS disk hits 100%)..."
          aria-label="What-if simulation scenario"
          className="min-w-0 flex-1 rounded border border-white/[0.16] bg-[#09090b] px-3 py-2 text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
        />

        <button
          type="submit"
          disabled={isStreaming || scenario.trim().length === 0}
          className={cn(
            "inline-flex shrink-0 items-center gap-1.5 rounded border border-white/[0.16] bg-[#141419] px-3.5 py-2 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-[#2b7fff] disabled:cursor-not-allowed disabled:opacity-50",
          )}
        >
          <Play className="size-3.5" />
          <span>{isStreaming ? "Running..." : "Run Sim"}</span>
        </button>
      </form>
    </div>
  );
}

export default SimBar;
