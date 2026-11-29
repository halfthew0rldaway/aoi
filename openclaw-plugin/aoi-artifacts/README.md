# AOI Artifacts OpenClaw plugin

This plugin exposes Friday's native artifact actions to OpenClaw. It calls the authenticated AOI Bridge API for create, revise, convert, delivery, and capability lookup. The API token is plugin configuration resolved by OpenClaw; no tool accepts credentials or endpoint URLs as model arguments.

## Configure

Set `plugins.entries.aoi-artifacts.config.baseUrl` to the AOI Bridge root URL and set `apiToken` to an OpenClaw SecretRef. The manifest declares `apiToken` as a secret input so OpenClaw resolves the reference before plugin activation and redacts it in settings.

The prompt hook adds the confirmed Bleu address preference to system context after the loaded session context. The delivery policy reads the host-provided current user message and grants a one-use, five-minute authorization for that same run only after a direct send request. The `before_tool_call` hook blocks sends with no matching authorization, including informational questions. OpenClaw must grant this non-bundled plugin conversation access, and prompt injection must remain allowed:

```json
{
  "plugins": {
    "entries": {
      "aoi-artifacts": {
        "enabled": true,
        "config": {
          "baseUrl": "https://aoi.example",
          "apiToken": { "source": "env", "provider": "default", "id": "FRIDAY_API_TOKEN" }
        },
        "hooks": {
          "allowConversationAccess": true,
          "allowPromptInjection": true
        }
      }
    }
  }
}
```

Use the SecretRef form supported by the local OpenClaw SecretRef providers. Do not replace it with a literal bearer token in checked-in config. The plugin sends `Authorization: Bearer <resolved token>` only to `baseUrl` and rejects redirects.

## Tools

- `create_artifact` creates a validated artifact in the current OpenClaw session.
- `revise_artifact` and `convert_artifact` create linked versions.
- `deliver_artifact` invokes Telegram delivery only after an enforceable same-turn user send request; the hook blocks repeat sends and requests phrased as how-to questions.
- XLSX table cells accept the bridge's typed formula object. The AOI Artifact Service validates the formula allowlist, table bounds, and recalculation work limit.
- `get_artifact_capabilities` reports enabled formats and operations.

The host supplied tool call ID is sent as the artifact correlation ID and returned with each result. OpenClaw 2026.11.4 does not expose a separate turn ID to plugin tool execution, so using the native tool call ID keeps every result bound to the exact host invocation. It is never accepted as a model argument. Create uses the host's current session ID (or session key when no session ID is available) as the AOI conversation ID.

The tool parameter schemas are fixed and reject extra root fields. Artifact IDs are validated before constructing service URLs. Cancellation signals are passed directly to `fetch`; network redirection is disabled so the configured bearer credential cannot be forwarded to another host.

## Local verification

```bash
npm ci
npm test
npm run plugin:build
openclaw plugins inspect aoi-artifacts --runtime --json
```

The build and tests do not install or enable the plugin in a live Gateway, edit Gateway config, or restart OpenClaw.
