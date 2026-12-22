import { makeScopedToolId } from '../../shared/utils/scoped-tool-id';
import { isRetiring } from '../../shared/utils/retirement';
import type { Tool } from './tool.service';

/** One tool as a connector lists it. */
export interface ConnectorToolRow {
  toolId: string;
  displayName: string;
  /** On for the next turn, whoever decided it. */
  on: boolean;
  /** An admin pinned it: on, and not the user's to change. */
  alwaysOn: boolean;
}

/** What a connector's tools look like to the user. */
export interface ConnectorToolSummary {
  tools: ConnectorToolRow[];
  onCount: number;
  /**
   * None of the connector's tools are on by the user's choice, and at least one
   * could be. A connected connector in this state is the silent failure:
   * connected, and the agent never gets its tools.
   */
  canTurnOn: boolean;
}

/** The tools that need this connector, in the list's order. */
export function toolsForConnector(tools: readonly Tool[], providerId: string): Tool[] {
  return tools.filter((t) => t.requiresOauthProvider === providerId);
}

/**
 * Whether the user has any part of this tool on by their own choice. A pinned
 * tool, or a server's pinned sub-tool, is on whatever the user does, so it says
 * nothing about what they chose. Mirrors `ToolCatalogService._user_has_on`.
 */
export function isOnByUser(tool: Tool): boolean {
  if (tool.alwaysOn) return false;
  const subs = tool.serverTools ?? [];
  if (subs.length > 0) return subs.some((s) => s.enabled && !s.alwaysOn);
  return tool.isEnabled;
}

export function summarizeConnectorTools(tools: readonly Tool[]): ConnectorToolSummary {
  const rows = tools.map((t) => ({
    toolId: t.toolId,
    displayName: t.displayName,
    on: t.isEnabled,
    alwaysOn: !!t.alwaysOn,
  }));
  const userHasAny = tools.some(isOnByUser);
  const anyTurnable = tools.some((t) => !t.alwaysOn && !isRetiring(t));
  return {
    tools: rows,
    onCount: rows.filter((r) => r.on).length,
    canTurnOn: !userHasAny && anyTurnable,
  };
}

/**
 * The preference writes that turn a connector's tools on, the same ones
 * `complete-consent` makes (`ToolCatalogService.enable_connector_tools`):
 * every tool but pinned and retiring ones, an MCP server with each of its
 * unpinned tools. Empty when the user already has one of them on, so a
 * subset they chose is never undone.
 */
export function connectorTurnOnPreferences(tools: readonly Tool[]): Record<string, boolean> {
  const prefs: Record<string, boolean> = {};
  if (tools.some(isOnByUser)) return prefs;
  for (const tool of tools) {
    if (tool.alwaysOn || isRetiring(tool)) continue;
    prefs[tool.toolId] = true;
    for (const sub of tool.serverTools ?? []) {
      if (!sub.alwaysOn) prefs[makeScopedToolId(tool.toolId, sub.name)] = true;
    }
  }
  return prefs;
}
