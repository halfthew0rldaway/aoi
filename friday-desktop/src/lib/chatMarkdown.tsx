import * as React from "react";
import { Check, Copy } from "lucide-react";

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = React.useState(false);
  return (
    <div className="fd-md-codewrap">
      <div className="fd-md-codehead">
        <span>{lang || "code"}</span>
        <button
          type="button"
          className="fd-md-copy-btn"
          onClick={() => {
            void navigator.clipboard?.writeText(code);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1200);
          }}
        >
          {copied ? <Check size={10} /> : <Copy size={10} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="fd-md-pre">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function renderInline(text: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = [];
  const regex = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<]+))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let key = 0;

  while ((m = regex.exec(text)) !== null) {
    if (m.index > last) {
      tokens.push(text.slice(last, m.index));
    }
    const full = m[0];
    if (full.startsWith("**") && full.endsWith("**")) {
      tokens.push(<strong key={key++}>{full.slice(2, -2)}</strong>);
    } else if (full.startsWith("`") && full.endsWith("`")) {
      tokens.push(
        <code key={key++} className="fd-md-inline-code">
          {full.slice(1, -1)}
        </code>,
      );
    } else if (full.startsWith("*") && full.endsWith("*")) {
      tokens.push(<em key={key++}>{full.slice(1, -1)}</em>);
    } else if (m[2] && m[3]) {
      tokens.push(
        <a key={key++} href={m[3]} target="_blank" rel="noreferrer" className="fd-md-link">
          {m[2]}
        </a>,
      );
    } else if (m[4]) {
      tokens.push(
        <a key={key++} href={m[4]} target="_blank" rel="noreferrer" className="fd-md-link">
          {m[4]}
        </a>,
      );
    }
    last = m.index + full.length;
  }

  if (last < text.length) {
    tokens.push(text.slice(last));
  }
  return tokens;
}

export function ChatMarkdown({ content }: { content: string }) {
  if (!content) return null;

  // Split by fenced code blocks first
  const parts = content.split(/```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g);
  const nodes: React.ReactNode[] = [];

  for (let i = 0; i < parts.length; i += 3) {
    const prose = parts[i] || "";
    const lang = parts[i + 1];
    const code = parts[i + 2];

    if (prose.trim()) {
      const blocks = prose.trim().split(/\r?\n\s*\r?\n/);
      blocks.forEach((block, bIdx) => {
        const lines = block.split(/\r?\n/);
        const first = lines[0]?.trim() || "";

        // Heading
        const headingMatch = first.match(/^(#{1,3})\s+(.+)$/);
        if (headingMatch && lines.length === 1) {
          const level = headingMatch[1].length;
          nodes.push(
            <div key={`h-${i}-${bIdx}`} className={`fd-md-h fd-md-h${level}`}>
              {renderInline(headingMatch[2])}
            </div>,
          );
          return;
        }

        // Unordered list
        if (lines.every((l) => /^\s*[-*•]\s+/.test(l))) {
          nodes.push(
            <ul key={`ul-${i}-${bIdx}`} className="fd-md-list">
              {lines.map((l, li) => (
                <li key={li}>{renderInline(l.replace(/^\s*[-*•]\s+/, ""))}</li>
              ))}
            </ul>,
          );
          return;
        }

        // Ordered list
        if (lines.every((l) => /^\s*\d+[.)]\s+/.test(l))) {
          nodes.push(
            <ol key={`ol-${i}-${bIdx}`} className="fd-md-list ordered">
              {lines.map((l, li) => (
                <li key={li}>{renderInline(l.replace(/^\s*\d+[.)]\s+/, ""))}</li>
              ))}
            </ol>,
          );
          return;
        }

        // Blockquote
        if (lines.every((l) => /^\s*>\s?/.test(l))) {
          nodes.push(
            <blockquote key={`bq-${i}-${bIdx}`} className="fd-md-quote">
              {lines.map((l, li) => (
                <React.Fragment key={li}>
                  {li > 0 && <br />}
                  {renderInline(l.replace(/^\s*>\s?/, ""))}
                </React.Fragment>
              ))}
            </blockquote>,
          );
          return;
        }

        // Standard paragraph (preserves single line breaks cleanly)
        nodes.push(
          <p key={`p-${i}-${bIdx}`} className="fd-md-p">
            {lines.map((l, li) => (
              <React.Fragment key={li}>
                {li > 0 && <br />}
                {renderInline(l)}
              </React.Fragment>
            ))}
          </p>,
        );
      });
    }

    if (code !== undefined) {
      nodes.push(<CodeBlock key={`cb-${i}`} lang={lang || ""} code={code.replace(/\r?\n$/, "")} />);
    }
  }

  return <div className="fd-md-root">{nodes}</div>;
}
