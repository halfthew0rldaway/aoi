import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import type {
  MemoryGraphData,
  KnowledgeFilter,
} from "@/types/nexus";

export type GraphLayoutRawRef =
  | { kind: "rule" | "intel" | "note" | "skill" | "dream"; index: number }
  | { kind: "causal"; label: string }
  | { kind: "empty" };

export type GraphLayoutWorkerCollection = "rules" | "edges" | "intel_nodes" | "notes";

export type GraphLayoutWorkerBatch = {
  rules: MemoryGraphData["rules"];
  edges: MemoryGraphData["edges"];
  intel_nodes: NonNullable<MemoryGraphData["intel_nodes"]>;
  notes: NonNullable<MemoryGraphData["notes"]>;
};

export type GraphLayoutWorkerRequest =
  | {
      type: "start";
      requestId: number;
      metadata: Pick<MemoryGraphData, "skills" | "dreams" | "matched_rule_ids">;
      options: {
        filter: KnowledgeFilter;
        matchedRuleIds?: number[];
        searchQuery: string;
      };
    }
  | {
      type: "batch";
      requestId: number;
      collection: GraphLayoutWorkerCollection;
      items: GraphLayoutWorkerBatch[GraphLayoutWorkerCollection];
    }
  | { type: "finish"; requestId: number };

export interface GraphLayoutWorkerReply {
  requestId: number;
  nodes?: Array<Omit<GraphNode3D, "raw"> & { rawRef: GraphLayoutRawRef }>;
  edges?: GraphEdge3D[];
  done?: boolean;
  error?: string;
}
