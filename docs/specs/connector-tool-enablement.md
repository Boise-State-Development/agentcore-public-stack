# Connecting a connector turns on its tools

**Status:** Implemented (backend, web and iOS)
**Switch:** `CONNECTOR_TOOL_AUTOENABLE_ENABLED` on app-api (`CDK_CONNECTOR_TOOL_AUTOENABLE_ENABLED`), default on, `false` turns it off. A rollout switch: retire it after a release without trouble.

## Problem

Two pieces of per-user state meet at a tool's `requires_oauth_provider`:

- **Connector:** the user's OAuth grant for one provider, held in AgentCore Identity (`apis/app_api/connectors/routes.py`).
- **Tool on/off:** the user's preferences (`PUT /tools/preferences`), sent on every turn as `enabled_tools`.

They can disagree two ways, and only one fixes itself:

| State | What happens |
|---|---|
| Tool on, not connected | `OAuthConsentHook` pauses the turn with `oauth_required` and both apps ask the user to connect. Self-correcting. |
| Connected, tool off | The agent never gets the tool, so nothing prompts. **Silent.** |

## Rule

When `POST /connectors/complete-consent` succeeds for a `provider_id`, `ToolCatalogService.enable_connector_tools` turns on the user's tools for that connector **if none of them are on**. If any is on, nothing changes.

- **Which tools:** every tool the user can access whose `requires_oauth_provider` is the connector. Always-on tools are neither counted nor written (the user didn't choose them, and they are on regardless). Retiring tools are never turned on, but one the user already has on counts as on. An MCP server is written with each of its unpinned sub-tools, as the picker's whole-server toggle does.
- **Why "none on" and not "every off tool":** connecting again (a token expired, a chat prompt after a disconnect) must not undo a subset the user chose. And stored preferences can't tell "never chosen" from "turned off": the terminal client writes an explicit value for every tool on each save. The connector as a whole can.
- **Only on `complete-consent`.** It is the one step where a connector goes from not connected to connected. `initiate-consent` returning `connected: true` means the user was already connected, so it changes nothing. A user connected before this shipped, with every tool off, gets a **Turn on** button on the Connectors page instead, which applies the same rule (`connectorTurnOnPreferences`) when they click it.
- **Disconnecting turns nothing off.** Reconnecting brings no prompt for a tool that is off, but a tool left on prompts for consent on its next use.
- **Best-effort.** A failure is logged and the consent still succeeds, like the sync-policy and schedule resumes beside it.

`complete-consent` returns the ids it turned on as `enabled_tool_ids` (additive; empty when nothing changed).

## Clients

- **Web:** `/oauth-complete` reads `enabled_tool_ids` and passes them on the completion message, and `OAuthConsentService` reloads `ToolService` when the list is non-empty, so every open tab's next turn sends them. The Connectors page speaks only of connectors, never tools, as iOS does: a connected connector with none of its tools on reads as *Connected, turned off* with **Turn on** (the same rule), and which tools are on stays on Customize › Tools.
- **iOS:** decodes the full `GET /tools/` rows but never shows a tool: the connectors screen speaks only of accounts. A connected connector with none of its tools on reads as *Connected, turned off* with **Turn on** (the same rule), and `ChatModel` drops its cached turn selection after a connect or a Turn on.

## Prompt cache

The tool list is part of the cacheable prefix. It changes here only when the user acts (connects, or presses Turn on), never during a turn. Connecting from an in-chat `oauth_required` prompt changes nothing: that prompt only appears because one of the connector's tools is on.

## Tests

- `backend/tests/apis/app_api/tools/test_connector_tool_autoenable.py`: the rule against the real catalog service.
- `backend/tests/apis/app_api/test_connectors_routes.py`: the route wiring, the kill switch, and already-connected `initiate-consent`.
- `frontend/ai.client/src/app/services/tool/connector-tools.spec.ts`, `customize/connectors/customize-connectors.page.spec.ts`, `oauth-complete/oauth-complete.page.spec.ts`, `services/oauth-consent/oauth-consent.service.spec.ts`.
- `infrastructure/test/connector-tool-autoenable.test.ts`: the switch reaches app-api only.
