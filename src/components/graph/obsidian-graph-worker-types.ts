import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import type {
  ObsidianGraphConfig,
  ObsidianNodeKind,
  ObsidianSimEdge,
  ObsidianSimNode,
} from "@/components/graph/obsidian-graph";

export type ObsidianGraphBuildRequest =
  | { type: "start"; requestId: number; config: ObsidianGraphConfig }
  | { type: "nodes"; requestId: number; items: GraphNode3D[] }
  | { type: "edges"; requestId: number; items: GraphEdge3D[] }
  | { type: "finish"; requestId: number };

export interface ObsidianGraphBuildReply {
  requestId: number;
  nodes?: Array<Omit<ObsidianSimNode, "sourceNode"> & { sourceNodeIndex: number }>;
  edges?: ObsidianSimEdge[];
  counts?: Record<ObsidianNodeKind, number>;
  done?: boolean;
  error?: string;
}
