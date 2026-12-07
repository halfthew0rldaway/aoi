import { buildConstellationLayout } from "@/components/graph/graph-layout";
import type {
  GraphLayoutRawRef,
  GraphLayoutWorkerReply,
  GraphLayoutWorkerRequest,
} from "@/components/graph/graph-layout-worker-types";
import type { MemoryGraphData } from "@/types/nexus";

const workerScope = globalThis as unknown as {
  addEventListener(
    type: "message",
    listener: (event: MessageEvent<GraphLayoutWorkerRequest>) => void,
  ): void;
  postMessage(message: GraphLayoutWorkerReply): void;
};

type LayoutOptions = Extract<GraphLayoutWorkerRequest, { type: "start" }>["options"];
const pending = new Map<number, { data: MemoryGraphData; options: LayoutOptions }>();

workerScope.addEventListener("message", (event) => {
  const message = event.data;
  if (message.type === "start") {
    pending.set(message.requestId, {
      data: {
        rules: [],
        edges: [],
        intel_nodes: [],
        notes: [],
        skills: message.metadata.skills,
        dreams: message.metadata.dreams,
        matched_rule_ids: message.metadata.matched_rule_ids,
      },
      options: message.options,
    });
    return;
  }

  const current = pending.get(message.requestId);
  if (!current) return;
  if (message.type === "batch") {
    (current.data[message.collection] as unknown[]).push(...(message.items as unknown[]));
    return;
  }

  pending.delete(message.requestId);
  try {
    const { data, options } = current;
    const layout = buildConstellationLayout(data, options);
    const ruleIndex = new Map(data.rules.map((item, index) => [item.id, index]));
    const intelIndex = new Map((data.intel_nodes ?? []).map((item, index) => [item.id, index]));
    const noteIndex = new Map((data.notes ?? []).map((item, index) => [item.id, index]));
    const skillIndex = new Map(data.skills.map((item, index) => [item.slug || String(index), index]));

    const replyNodes = layout.nodes.map(({ raw: _raw, ...node }) => {
      let rawRef: GraphLayoutRawRef = { kind: "empty" };
      if (node.id.startsWith("intel:")) {
        const index = intelIndex.get(Number(node.id.slice("intel:".length)));
        if (index !== undefined) rawRef = { kind: "intel", index };
      } else if (node.id.startsWith("rule:")) {
        const index = ruleIndex.get(Number(node.id.slice("rule:".length)));
        if (index !== undefined) rawRef = { kind: "rule", index };
      } else if (node.id.startsWith("note:")) {
        const index = noteIndex.get(Number(node.id.slice("note:".length)));
        if (index !== undefined) rawRef = { kind: "note", index };
      } else if (node.id.startsWith("skill:")) {
        const index = skillIndex.get(node.id.slice("skill:".length));
        if (index !== undefined) rawRef = { kind: "skill", index };
      } else if (node.id.startsWith("dream:")) {
        const index = Number(node.id.slice("dream:".length).split(":", 1)[0]);
        if (Number.isInteger(index) && index >= 0 && index < data.dreams.length) {
          rawRef = { kind: "dream", index };
        }
      } else if (node.id.startsWith("causal:")) {
        rawRef = { kind: "causal", label: node.id.slice("causal:".length) };
      }
      return { ...node, rawRef };
    });

    const batchCount = Math.max(
      Math.ceil(replyNodes.length / 1000),
      Math.ceil(layout.edges.length / 2000),
    );
    for (let batch = 0; batch < batchCount; batch += 1) {
      const nodeStart = batch * 1000;
      const edgeStart = batch * 2000;
      workerScope.postMessage({
        requestId: message.requestId,
        nodes: replyNodes.slice(nodeStart, nodeStart + 1000),
        edges: layout.edges.slice(edgeStart, edgeStart + 2000),
      });
    }
    workerScope.postMessage({ requestId: message.requestId, done: true });
  } catch (error) {
    workerScope.postMessage({
      requestId: message.requestId,
      error: error instanceof Error ? error.message : "Graph layout failed",
    });
  }
});
