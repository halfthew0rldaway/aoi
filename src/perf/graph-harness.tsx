import * as React from "react";
import { createRoot } from "react-dom/client";
import { NeuralLabView } from "@/components/graph/NeuralLabView";
import { ObsidianForceGraph } from "@/components/graph/ObsidianForceGraph";
import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import type { MemoryGraphData } from "@/types/nexus";
import "../index.css";

declare global {
  interface Window {
    __graphReadyAt?: number;
    __graphStartedAt?: number;
    __inputReadyAt?: number;
    __dataPreparedAt?: number;
    __aoiGraphPerf?: boolean;
    __benchmarkStartedAt?: number;
    __browserErrors?: string[];
    __longTasks?: Array<{
      startTime: number;
      duration: number;
      attribution?: string[];
    }>;
  }
}

const longTasks: NonNullable<Window["__longTasks"]> = [];
window.__longTasks = longTasks;
window.__aoiGraphPerf = true;
window.__benchmarkStartedAt = performance.now();
window.__browserErrors = [];
window.addEventListener("error", (event) => window.__browserErrors?.push(event.message));
window.addEventListener("unhandledrejection", (event) => {
  window.__browserErrors?.push(String(event.reason));
});
if ("PerformanceObserver" in window) {
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        const attributed = entry as PerformanceEntry & {
          attribution?: Array<{
            containerType?: string;
            containerName?: string;
            containerId?: string;
          }>;
        };
        longTasks.push({
          startTime: entry.startTime,
          duration: entry.duration,
          attribution: attributed.attribution?.map((item) =>
            [item.containerType, item.containerName, item.containerId]
              .filter(Boolean)
              .join(":"),
          ),
        });
      }
    }).observe({ type: "longtask", buffered: true });
  } catch { /* Long Task API may not be enabled in headless mode. */ }
}

const params = new URLSearchParams(location.search);
const count = Math.max(1, Math.min(50000, Number(params.get("n") || 1000)));
const edgeCount = Math.floor(count * 1.5);
const labMode = params.get("mode") === "lab";
const SYNTHETIC_BATCH_SIZE = 500;

type GeneratedGraph = {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  graphData: MemoryGraphData | null;
};

async function createGraphData(): Promise<GeneratedGraph> {
  const nodes: GraphNode3D[] = [];
  const edges: GraphEdge3D[] = [];
  const rules: MemoryGraphData["rules"] = [];
  const causalEdges: MemoryGraphData["edges"] = [];
  const yieldToBrowser = () => new Promise<void>((resolve) => window.setTimeout(resolve, 0));

  for (let offset = 0; offset < count; offset += SYNTHETIC_BATCH_SIZE) {
    const end = Math.min(offset + SYNTHETIC_BATCH_SIZE, count);
    for (let i = offset; i < end; i += 1) {
      if (labMode) {
        rules.push({
          id: i + 1,
          timestamp: "2026-01-01T00:00:00Z",
          category: "audio",
          lesson: `Audio preference and project knowledge item ${i}`,
        });
      } else {
        nodes.push({
          id: `rule:${i}`,
          kind: "rule",
          label: `Audio preference and project knowledge item ${i}`,
          sublabel: "Audio Â· personal reference",
          position: [0, 0, 0],
          highlighted: false,
          dim: false,
          raw: { category: "audio", lesson: `Audio preference and project knowledge item ${i}` },
        } as GraphNode3D);
      }
    }
    await yieldToBrowser();
  }

  for (let offset = 0; offset < edgeCount; offset += SYNTHETIC_BATCH_SIZE) {
    const end = Math.min(offset + SYNTHETIC_BATCH_SIZE, edgeCount);
    for (let i = offset; i < end; i += 1) {
      if (labMode) {
        causalEdges.push({
          id: i + 1,
          cause: `Cause ${i % Math.min(count, 10000)}`,
          relation: "related",
          effect: `Effect ${(i * 7 + 1) % Math.min(count, 10000)}`,
          confidence: 0.8,
          evidence_count: 1,
          updated_at: "2026-01-01T00:00:00Z",
        });
      } else {
        const from = i % count;
        const to = (i + 1 + Math.floor(i / count)) % count;
        edges.push({
          id: `edge:${i}`,
          fromId: `rule:${from}`,
          toId: `rule:${to}`,
          from: [0, 0, 0],
          to: [0, 0, 0],
          relation: "related",
          confidence: 0.8,
          active: false,
        });
      }
    }
    await yieldToBrowser();
  }

  return {
    nodes,
    edges,
    graphData: labMode
      ? { rules, edges: causalEdges, skills: [], dreams: [], matched_rule_ids: [] }
      : null,
  };
}

function GraphBench() {
  const [generated, setGenerated] = React.useState<GeneratedGraph | null>(null);

  React.useEffect(() => {
    let disposed = false;
    void createGraphData().then((graph) => {
      if (disposed) return;
      setGenerated(graph);
      window.__dataPreparedAt = performance.now();
      window.__inputReadyAt = window.__dataPreparedAt;
      window.__graphStartedAt = window.__inputReadyAt;
    });
    return () => {
      disposed = true;
    };
  }, []);

  React.useEffect(() => {
    let frameId = 0;
    let disposed = false;
    const waitForGraph = () => {
      if (disposed) return;
      const graph = document.querySelector<HTMLElement>("[data-testid='obsidian-force-graph']");
      const layout = document.querySelector<HTMLElement>("[data-layout-ready]");
      const layoutReady = !labMode || layout?.dataset.layoutReady === "true";
      if (graph?.dataset.graphReady === "true" && layoutReady) {
        frameId = requestAnimationFrame(() => {
          if (!disposed) window.__graphReadyAt = performance.now();
        });
        return;
      }
      frameId = requestAnimationFrame(waitForGraph);
    };
    frameId = requestAnimationFrame(waitForGraph);
    return () => {
      disposed = true;
      cancelAnimationFrame(frameId);
    };
  }, []);

  if (!generated) {
    return <div data-testid="graph-benchmark-loading" aria-label="Preparing benchmark data" />;
  }

  if (labMode && generated.graphData) {
    return (
      <div style={{ width: "100vw", height: "100vh" }}>
        <NeuralLabView graphData={generated.graphData} />
      </div>
    );
  }
  return (
    <div style={{ width: "100vw", height: "100vh" }}>
      <ObsidianForceGraph nodes={generated.nodes} edges={generated.edges} selectedNodeId={null} onSelectNode={() => {}} />
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<GraphBench />);
