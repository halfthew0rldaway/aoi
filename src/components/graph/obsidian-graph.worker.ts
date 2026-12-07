import { buildObsidianGraph } from "@/components/graph/obsidian-graph";
import type {
  ObsidianGraphBuildReply,
  ObsidianGraphBuildRequest,
} from "@/components/graph/obsidian-graph-worker-types";
import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";

const workerScope = globalThis as unknown as {
  addEventListener(
    type: "message",
    listener: (event: MessageEvent<ObsidianGraphBuildRequest>) => void,
  ): void;
  postMessage(message: ObsidianGraphBuildReply): void;
};

const pending = new Map<
  number,
  { nodes: GraphNode3D[]; edges: GraphEdge3D[]; config: Parameters<typeof buildObsidianGraph>[2] }
>();

workerScope.addEventListener("message", (event) => {
  const message = event.data;
  if (message.type === "start") {
    pending.set(message.requestId, { nodes: [], edges: [], config: message.config });
    return;
  }

  const current = pending.get(message.requestId);
  if (!current) return;
  if (message.type === "nodes") {
    current.nodes.push(...message.items);
    return;
  }
  if (message.type === "edges") {
    current.edges.push(...message.items);
    return;
  }

  pending.delete(message.requestId);
  try {
    const graph = buildObsidianGraph(current.nodes, current.edges, current.config);
    const sourceIndexById = new Map<string, number>();
    current.nodes.forEach((node, index) => sourceIndexById.set(node.id, index));
    const counts = { hub: 0, rule: 0, causal: 0, skill: 0, dream: 0, note: 0 };
    for (const node of graph.nodes) counts[node.kind] += 1;
    const graphNodes = graph.nodes.map(({ sourceNode, ...node }) => ({
      ...node,
      sourceNodeIndex: sourceNode ? sourceIndexById.get(sourceNode.id) ?? -1 : -1,
    }));
    const batchCount = Math.max(
      Math.ceil(graphNodes.length / 1000),
      Math.ceil(graph.edges.length / 2000),
    );
    for (let batch = 0; batch < batchCount; batch += 1) {
      const nodeStart = batch * 1000;
      const edgeStart = batch * 2000;
      workerScope.postMessage({
        requestId: message.requestId,
        nodes: graphNodes.slice(nodeStart, nodeStart + 1000),
        edges: graph.edges.slice(edgeStart, edgeStart + 2000),
      });
    }
    workerScope.postMessage({ requestId: message.requestId, done: true, counts });
  } catch (error) {
    workerScope.postMessage({
      requestId: message.requestId,
      error: error instanceof Error ? error.message : "Graph build failed",
    });
  }
});
