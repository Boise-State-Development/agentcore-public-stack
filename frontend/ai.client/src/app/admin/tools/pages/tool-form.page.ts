import {
  Component,
  ChangeDetectionStrategy,
  inject,
  signal,
  computed,
  OnInit,
  effect,
} from '@angular/core';
import { Router, ActivatedRoute, RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import {
  AbstractControl,
  FormArray,
  FormBuilder,
  FormGroup,
  ReactiveFormsModule,
  ValidationErrors,
  Validators,
} from '@angular/forms';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowLeft,
  heroServer,
  heroUserGroup,
  heroLink,
  heroShieldCheck,
  heroPlus,
  heroTrash,
  heroExclamationTriangle,
} from '@ng-icons/heroicons/outline';
import { AdminToolService } from '../services/admin-tool.service';
import { FEATURES } from '../../../services/features';
import { SpinnerComponent } from '../../../components/spinner/spinner.component';
import { ConnectorsService } from '../../connectors/services/connectors.service';
import {
  TOOL_CATEGORIES,
  TOOL_PROTOCOLS,
  TOOL_STATUSES,
  MCP_TRANSPORTS,
  MCP_AUTH_TYPES,
  A2A_AUTH_TYPES,
  GATEWAY_LISTING_MODES,
  GATEWAY_CREDENTIAL_TYPES,
  GATEWAY_SUPPORTED_OAUTH_GRANT_TYPE,
  MCPServerConfig,
  MCPToolEntry,
  A2AAgentConfig,
  MCPGatewayConfig,
  GatewayTargetKind,
  WEB_SEARCH_CONNECTOR_PRESET,
  WEB_SEARCH_DEFAULT_VERSION,
  parseDomainList,
  ToolProtocol,
  detectAwsServiceFromUrl,
  extractAwsRegionFromUrl,
  ToolEnablement,
  toolEnablementOf,
  toolEnablementFlags,
  HEADER_NAME_PATTERN,
  MAX_CUSTOM_HEADERS,
  isReservedHeaderName,
} from '../models/admin-tool.model';

export interface MCPToolRowValue {
  name?: string;
  needsApproval?: boolean;
  alwaysOn?: boolean;
  readOnly?: boolean;
  writes?: boolean;
  description?: string | null;
}

/** One per-tool row as the API takes it. `readOnly` gives way to `writes`: a tool can't be both. */
export function toolEntryOf(row: MCPToolRowValue): MCPToolEntry {
  const writes = !!row.writes;
  return {
    name: (row.name ?? '').trim(),
    needsApproval: !!row.needsApproval,
    alwaysOn: !!row.alwaysOn,
    readOnly: !writes && !!row.readOnly,
    writes,
    description: row.description?.trim() || null,
  };
}

function reservedHeaderValidator(control: AbstractControl): ValidationErrors | null {
  return isReservedHeaderName(control.value ?? '') ? { reservedHeader: true } : null;
}

@Component({
  selector: 'app-tool-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, ReactiveFormsModule, NgIcon, SpinnerComponent],
  providers: [provideIcons({ heroArrowLeft, heroServer, heroUserGroup, heroLink, heroShieldCheck, heroPlus, heroTrash, heroExclamationTriangle })],
  template: `
    <div class="min-h-dvh">
      <div class="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
        <!-- Back link -->
        <a
          routerLink="/admin/tools"
          class="mb-6 inline-flex items-center gap-2 text-sm/6 font-medium text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
        >
          <ng-icon name="heroArrowLeft" class="size-4" aria-hidden="true" />
          Back to Tools
        </a>

        <!-- Page Header -->
        <div class="mb-8">
          <h1 class="text-2xl/8 font-bold text-gray-900 dark:text-white">
            {{ isEditMode() ? 'Edit Tool' : 'Create Tool' }}
          </h1>
          <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
            {{ isEditMode() ? 'Update tool metadata and settings.' : 'Add a new tool to the catalog.' }}
          </p>
        </div>

        <!-- Loading State -->
        @if (loading()) {
          <div class="flex h-64 items-center justify-center">
            <app-spinner size="lg" label="Loading" />
          </div>
        } @else {
          <!-- Form -->
          <form [formGroup]="form" (ngSubmit)="onSubmit()" class="space-y-8">
            <!-- Basic Information -->
            <section class="space-y-4">
              <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">Basic information</h2>

              <!-- Tool ID (only for create) -->
              @if (!isEditMode()) {
                <div>
                  <label for="toolId" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Tool ID <span class="text-state-danger-600">*</span>
                  </label>
                  <input
                    id="toolId"
                    type="text"
                    formControlName="toolId"
                    placeholder="e.g., my_custom_tool"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                    [class.border-state-danger-500]="form.get('toolId')?.invalid && form.get('toolId')?.touched"
                  />
                  @if (form.get('toolId')?.invalid && form.get('toolId')?.touched) {
                    <p class="mt-1 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
                      Tool ID must be 3-50 characters, lowercase letters, numbers, and underscores only.
                    </p>
                  }
                </div>
              }

              <!-- Display Name -->
              <div>
                <label for="displayName" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                  Display Name <span class="text-state-danger-600">*</span>
                </label>
                <input
                  id="displayName"
                  type="text"
                  formControlName="displayName"
                  placeholder="e.g., My Custom Tool"
                  class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  [class.border-state-danger-500]="form.get('displayName')?.invalid && form.get('displayName')?.touched"
                />
                @if (form.get('displayName')?.invalid && form.get('displayName')?.touched) {
                  <p class="mt-1 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
                    Display name is required (1-100 characters).
                  </p>
                }
              </div>

              <!-- Description -->
              <div>
                <label for="description" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                  Description <span class="text-state-danger-600">*</span>
                </label>
                <textarea
                  id="description"
                  formControlName="description"
                  rows="3"
                  placeholder="Describe what this tool does..."
                  class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  [class.border-state-danger-500]="form.get('description')?.invalid && form.get('description')?.touched"
                ></textarea>
                @if (form.get('description')?.invalid && form.get('description')?.touched) {
                  <p class="mt-1 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
                    Description is required (max 500 characters).
                  </p>
                }
              </div>

              <!-- Category and Protocol Row -->
              <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label for="category" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Category
                  </label>
                  <select
                    id="category"
                    formControlName="category"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                  >
                    @for (cat of categories; track cat.value) {
                      <option [value]="cat.value">{{ cat.label }}</option>
                    }
                  </select>
                </div>

                <div>
                  <label for="protocol" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Protocol
                  </label>
                  <select
                    id="protocol"
                    formControlName="protocol"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                  >
                    @for (proto of protocols; track proto.value) {
                      <option [value]="proto.value">{{ proto.label }}</option>
                    }
                  </select>
                  @if (selectedProtocol()) {
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      {{ getProtocolDescription(selectedProtocol()) }}
                    </p>
                  }
                </div>
              </div>
            </section>

            <!-- MCP External Server Configuration -->
            @if (selectedProtocol() === 'mcp_external') {
              <section class="space-y-4 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroServer" class="size-5 text-gray-400 dark:text-gray-500" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">MCP server configuration</h2>
                </div>

                <!-- Server URL -->
                <div>
                  <label for="mcpServerUrl" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Server URL <span class="text-state-danger-600">*</span>
                  </label>
                  <input
                    id="mcpServerUrl"
                    type="url"
                    formControlName="mcpServerUrl"
                    placeholder="https://xxx.lambda-url.us-west-2.on.aws/"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  />
                  <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                    Lambda Function URL or API Gateway endpoint
                  </p>
                </div>

                <!-- Transport and Auth Row -->
                <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label for="mcpTransport" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Transport
                    </label>
                    <select
                      id="mcpTransport"
                      formControlName="mcpTransport"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    >
                      @for (transport of mcpTransports; track transport.value) {
                        <option [value]="transport.value">{{ transport.label }}</option>
                      }
                    </select>
                  </div>

                  <div>
                    <label for="mcpAuthType" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Authentication
                    </label>
                    <select
                      id="mcpAuthType"
                      formControlName="mcpAuthType"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    >
                      @for (auth of mcpAuthTypes; track auth.value) {
                        <option [value]="auth.value">{{ auth.label }}</option>
                      }
                    </select>
                  </div>
                </div>

                <!-- AWS Region (shown for aws-iam auth) -->
                @if (form.get('mcpAuthType')?.value === 'aws-iam') {
                  <div>
                    <label for="mcpAwsRegion" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      AWS Region
                    </label>
                    <input
                      id="mcpAwsRegion"
                      type="text"
                      formControlName="mcpAwsRegion"
                      placeholder="us-west-2 (auto-detected from URL if blank)"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                    />
                  </div>
                }

                <!-- API Key Header (shown for api-key auth) -->
                @if (form.get('mcpAuthType')?.value === 'api-key') {
                  <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label for="mcpApiKeyHeader" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        API Key Header
                      </label>
                      <input
                        id="mcpApiKeyHeader"
                        type="text"
                        formControlName="mcpApiKeyHeader"
                        placeholder="x-api-key"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                      />
                    </div>
                    <div>
                      <label for="mcpSecretArn" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Secret ARN
                      </label>
                      <input
                        id="mcpSecretArn"
                        type="text"
                        formControlName="mcpSecretArn"
                        placeholder="arn:aws:secretsmanager:..."
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                      />
                    </div>
                  </div>
                }

                <!-- Custom Headers -->
                <div formArrayName="mcpHeaders">
                  <div class="mb-2 flex items-center justify-between">
                    <span class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Custom headers
                    </span>
                    <button
                      type="button"
                      (click)="addMcpHeader()"
                      [disabled]="mcpHeadersArray.length >= maxCustomHeaders"
                      class="inline-flex items-center gap-1 rounded-2xl px-2.5 py-1 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-primary-accessible-dark dark:hover:bg-gray-700 dark:hover:text-primary-50"
                    >
                      <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
                      Add Header
                    </button>
                  </div>
                  @if (mcpHeadersArray.length > 0) {
                    <div class="space-y-2">
                      @for (row of mcpHeadersArray.controls; track row) {
                        <div [formGroupName]="$index" class="flex items-start gap-2 rounded-2xl border border-gray-200 bg-white p-2 dark:border-gray-700 dark:bg-gray-800">
                          <input
                            type="text"
                            formControlName="name"
                            placeholder="X-Header-Name"
                            autocomplete="off"
                            [attr.aria-label]="'Header name ' + ($index + 1)"
                            class="block w-2/5 rounded-2xl border border-gray-300 bg-white px-3 py-1.5 font-mono text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                          />
                          <input
                            type="text"
                            formControlName="value"
                            placeholder="value"
                            autocomplete="off"
                            [attr.aria-label]="'Header value ' + ($index + 1)"
                            class="block min-w-0 flex-1 rounded-2xl border border-gray-300 bg-white px-3 py-1.5 font-mono text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                          />
                          <button
                            type="button"
                            (click)="removeMcpHeader($index)"
                            [attr.aria-label]="'Remove header ' + ($index + 1)"
                            class="flex size-8 shrink-0 items-center justify-center rounded-2xl text-gray-400 hover:bg-state-danger-50 hover:text-state-danger-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-state-danger-500 dark:text-gray-500 dark:hover:bg-state-danger-900/20 dark:hover:text-state-danger-400"
                          >
                            <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                          </button>
                        </div>
                        @if (reservedHeaderName(row.get('name')?.value); as reserved) {
                          <p class="text-xs/5 text-state-danger-600 dark:text-state-danger-400">
                            {{ reserved }} is set by the connection's transport or authentication and can't be a custom header.
                          </p>
                        }
                      }
                    </div>
                  }
                  <p class="mt-2 text-xs/5 text-gray-500 dark:text-gray-400">
                    Sent with every request to this server, and used by "Discover from server" — for example
                    <code class="font-mono">X-MCP-Toolsets: issues,context</code> for GitHub's MCP server.
                    Values are stored and shown in plain text: never put a secret here.
                  </p>
                </div>

                <!-- MCP Tools -->
                <div formArrayName="mcpTools">
                  <div class="mb-2 flex items-center justify-between">
                    <span class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Available Tools
                    </span>
                    <div class="flex items-center gap-1">
                      <button
                        type="button"
                        (click)="discoverMcpTools()"
                        [disabled]="discovering() || !form.get('mcpServerUrl')?.value"
                        class="inline-flex items-center gap-1 rounded-2xl px-2.5 py-1 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-primary-accessible-dark dark:hover:bg-gray-700 dark:hover:text-primary-50"
                      >
                        {{ discovering() ? 'Discovering…' : 'Discover from server' }}
                      </button>
                      <button
                        type="button"
                        (click)="addMcpTool()"
                        class="inline-flex items-center gap-1 rounded-2xl px-2.5 py-1 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark dark:hover:bg-gray-700 dark:hover:text-primary-50"
                      >
                        <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
                        Add Tool
                      </button>
                    </div>
                  </div>
                  @if (discoverError()) {
                    <p class="mb-2 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
                      {{ discoverError() }}
                    </p>
                  }

                  @if (mcpToolsArray.length === 0) {
                    <p class="text-xs/5 italic text-gray-500 dark:text-gray-400">
                      No tools listed. Leave empty to discover tools at runtime — per-tool approval flags will not apply.
                    </p>
                  } @else {
                    <p class="mb-2 text-xs/5 text-gray-500 dark:text-gray-400">
                      Only the tools listed here are offered to the model. Remove every row to expose all of the server's tools.
                    </p>
                    <div class="space-y-2">
                      @for (row of mcpToolsArray.controls; track row) {
                        <div [formGroupName]="$index" class="flex items-start gap-2 rounded-2xl border border-gray-200 bg-white p-2 dark:border-gray-700 dark:bg-gray-800">
                          <div class="flex-1">
                            <input
                              type="text"
                              formControlName="name"
                              placeholder="tool_name"
                              [attr.aria-label]="'Tool name ' + ($index + 1)"
                              class="block w-full rounded-2xl border border-gray-300 bg-white px-3 py-1.5 font-mono text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                            />
                          </div>
                          <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300">
                            <input
                              type="checkbox"
                              formControlName="needsApproval"
                              class="size-4 rounded border-gray-300 text-state-warning-600 focus:ring-2 focus:ring-state-warning-500 dark:border-gray-600 dark:bg-gray-800"
                            />
                            <span>Needs approval</span>
                          </label>
                          <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300">
                            <input
                              type="checkbox"
                              formControlName="alwaysOn"
                              class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                            />
                            <span>Always on</span>
                          </label>
                          <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300" title="Only reads. A personal assistant's loop check must be read-only.">
                            <input
                              type="checkbox"
                              formControlName="readOnly"
                              class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                            />
                            <span>Read-only</span>
                            @if (row.get('writes')?.value) {
                              <span class="text-gray-500 dark:text-gray-400">(not with a write)</span>
                            }
                          </label>
                          <button
                            type="button"
                            (click)="removeMcpTool($index)"
                            [attr.aria-label]="'Remove tool ' + ($index + 1)"
                            class="flex size-8 shrink-0 items-center justify-center rounded-2xl text-gray-400 hover:bg-state-danger-50 hover:text-state-danger-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-state-danger-500 dark:text-gray-500 dark:hover:bg-state-danger-900/20 dark:hover:text-state-danger-400"
                          >
                            <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                          </button>
                        </div>
                      }
                    </div>
                  }
                  <p class="mt-2 text-xs/5 text-gray-500 dark:text-gray-400">
                    Tools flagged "Needs approval" will pause the agent for user confirmation before invocation.
                    Tools flagged "Always on" are pinned into every turn for users whose roles grant this
                    server — pin individual tools here rather than the whole server, so only what earns its
                    place is sent to the model on every turn.
                  </p>
                </div>

                <!-- Health Check -->
                <label class="flex items-center gap-3">
                  <input
                    type="checkbox"
                    formControlName="mcpHealthCheckEnabled"
                    class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                  />
                  <span class="text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Enable health checks
                  </span>
                </label>

                @if (features.mcpElicitation) {
                  <!-- MCP form elicitation (docs/specs/mcp-elicitation.md §6) -->
                  <label class="flex items-start gap-3">
                    <input
                      type="checkbox"
                      formControlName="mcpElicitationEnabled"
                      aria-describedby="mcp-elicitation-help"
                      class="mt-0.5 size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                    />
                    <span class="flex-1">
                      <span class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Allow this server to ask users for input
                      </span>
                      <span id="mcp-elicitation-help" class="mt-1 block text-sm/6 text-gray-600 dark:text-gray-400">
                        The server may pause a tool call to show the user a form, such as typing a
                        repository's name to confirm deleting it. Some servers then offer tools they hide
                        otherwise. With tools listed above, only those tools are offered. With none
                        listed, every tool the server offers is, including those.
                      </span>
                    </span>
                  </label>
                }
              </section>

              <!-- Forward App Authentication Token -->
              <section class="space-y-3 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroShieldCheck" class="size-5 text-state-warning-600 dark:text-state-warning-400" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">Forward app authentication token</h2>
                </div>

                <label class="flex items-start gap-3">
                  <input
                    type="checkbox"
                    formControlName="forwardAuthToken"
                    class="mt-0.5 size-4 rounded border-gray-300 text-state-warning-600 focus:ring-2 focus:ring-state-warning-500 dark:border-gray-600 dark:bg-gray-800"
                  />
                  <span class="flex-1">
                    <span class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Forward user's OIDC token to MCP server
                    </span>
                    <span class="mt-1 block text-sm/6 text-gray-600 dark:text-gray-400">
                      The user's authentication token from app login will be sent in the Authorization header.
                      The MCP server validates the JWT and extracts user identity from claims.
                    </span>
                  </span>
                </label>

                @if (form.get('forwardAuthToken')?.value) {
                  <div class="rounded-2xl border border-state-warning-300 bg-state-warning-50 p-4 dark:border-state-warning-700 dark:bg-state-warning-900/30">
                    <p class="mb-1 text-sm/6 font-medium text-state-warning-900 dark:text-state-warning-100">
                      Security notice
                    </p>
                    <p class="text-sm/6 text-state-warning-800 dark:text-state-warning-200">
                      Only enable this for MCP servers you control. The user's authentication token will be sent
                      in the Authorization header. The MCP server should validate the JWT signature and extract
                      user identity from the token claims. Set the MCP Authentication Type to "None" above.
                    </p>
                  </div>
                }

                <!-- Token exchange (RFC 8693) — for APIs that trust a different issuer -->
                <div class="border-t border-gray-200 pt-6 dark:border-gray-700">
                  <label for="tokenExchangeAudience" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Or exchange the token first (RFC 8693)
                  </label>
                  <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
                    Use when the target API trusts a <em>different</em> issuer than this app — for example an
                    existing institutional token service. The user's token is traded for one that API already
                    accepts, so the API needs no changes. Leave blank to disable.
                  </p>
                  <input
                    id="tokenExchangeAudience"
                    type="text"
                    formControlName="tokenExchangeAudience"
                    placeholder="target application id (audience), e.g. a GUID from your token service"
                    class="mt-2 block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm/6 text-gray-900 placeholder-gray-400 shadow-xs focus:border-primary-500 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder-gray-500"
                  />

                  @if (form.get('tokenExchangeAudience')?.value) {
                    <div class="mt-3 rounded-2xl border border-state-warning-300 bg-state-warning-50 p-4 dark:border-state-warning-700 dark:bg-state-warning-900/30">
                      <p class="mb-1 text-sm/6 font-medium text-state-warning-900 dark:text-state-warning-100">
                        Requires configuration
                      </p>
                      <p class="text-sm/6 text-state-warning-800 dark:text-state-warning-200">
                        The platform must be deployed with a token exchange endpoint configured, and this
                        deployment's client secret populated, or these tools will not load. Set the MCP
                        Authentication Type to "None" above — the exchanged token uses the Authorization header,
                        so it cannot be combined with SigV4.
                      </p>
                      <p class="mt-2 text-sm/6 text-state-warning-800 dark:text-state-warning-200">
                        Tool discovery below does not exchange tokens, so a server that requires
                        authentication to list its tools will return nothing here.
                      </p>
                    </div>
                  }
                </div>
              </section>

              <!-- User OAuth Connector -->
              <section class="space-y-3 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroLink" class="size-5 text-accent-3-700 dark:text-accent-3-300" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">User OAuth connector</h2>
                </div>
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">
                  If this tool requires access to a user's external account (e.g., Google Workspace, Microsoft 365),
                  select the OAuth provider. The user's access token will be passed to the MCP server.
                </p>
                <div>
                  <label for="requiresOauthProvider" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Required OAuth provider
                  </label>
                  <select
                    id="requiresOauthProvider"
                    formControlName="requiresOauthProvider"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                  >
                    <option [value]="''">None - No user OAuth required</option>
                    @for (provider of oauthProviders(); track provider.providerId) {
                      <option [value]="provider.providerId">{{ provider.displayName }}</option>
                    }
                  </select>
                  <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                    Users must connect this connector before using the tool. Manage connectors in
                    <a routerLink="/admin/connectors" class="font-medium text-primary-accessible hover:underline dark:text-primary-accessible-dark">Connectors</a>.
                  </p>
                </div>
              </section>
            }

            <!-- User OAuth Connector for a built-in tool that calls a vendor API as the user -->
            @if (selectedProtocol() === 'local') {
              <section class="space-y-3 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroLink" class="size-5 text-accent-3-700 dark:text-accent-3-300" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">User OAuth connector</h2>
                </div>
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">
                  Only for a built-in tool that calls an external service on the user's behalf — the Zoom,
                  Google Calendar and GitHub meeting tools. Pick the connector whose token the tool should use;
                  the user is asked to connect it the first time the tool runs. Leave as "None" for every other
                  built-in tool.
                </p>
                <div>
                  <label for="localRequiresOauthProvider" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Required OAuth provider
                  </label>
                  <select
                    id="localRequiresOauthProvider"
                    formControlName="requiresOauthProvider"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-hidden focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                  >
                    <option [value]="''">None - No user OAuth required</option>
                    @for (provider of oauthProviders(); track provider.providerId) {
                      <option [value]="provider.providerId">{{ provider.displayName }}</option>
                    }
                  </select>
                  <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                    Manage connectors in
                    <a routerLink="/admin/connectors" class="font-medium text-primary-accessible hover:underline dark:text-primary-accessible-dark">Connectors</a>.
                  </p>
                </div>
              </section>
            }

            <!-- MCP Gateway Target Configuration -->
            @if (selectedProtocol() === 'mcp') {
              <section class="space-y-4 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroServer" class="size-5 text-gray-400 dark:text-gray-500" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">Gateway target configuration</h2>
                </div>
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">
                  Registers a target on the centralized AgentCore Gateway: an externally deployed MCP server, or a
                  built-in AgentCore connector. Saving creates the live Gateway target in AWS; if that fails the
                  catalog entry is not saved.
                </p>

                <fieldset>
                  <legend class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">Target type</legend>
                  <div class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                    @for (kind of gatewayTargetKinds; track kind.value) {
                      <label
                        class="flex cursor-pointer items-start gap-2 rounded-2xl border border-gray-200 bg-white p-3 has-checked:border-primary-500 has-checked:ring-1 has-checked:ring-primary-500 has-disabled:cursor-not-allowed has-disabled:opacity-60 dark:border-gray-700 dark:bg-gray-800"
                      >
                        <input
                          type="radio"
                          formControlName="gwTargetKind"
                          [value]="kind.value"
                          class="mt-1 size-4 border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                        />
                        <span>
                          <span class="block text-sm/6 font-medium text-gray-900 dark:text-white">{{ kind.label }}</span>
                          <span class="block text-xs/5 text-gray-500 dark:text-gray-400">{{ kind.description }}</span>
                        </span>
                      </label>
                    }
                  </div>
                  @if (isEditMode()) {
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      The target type can't change on an existing target; delete and recreate the tool instead.
                    </p>
                  }
                </fieldset>

                <!-- Target name and endpoint -->
                <div>
                  <label for="gwTargetName" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Target name <span class="text-state-danger-600">*</span>
                  </label>
                  <input
                    id="gwTargetName"
                    type="text"
                    formControlName="gwTargetName"
                    placeholder="weather-search"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  />
                  <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                    Unique name for the target on the gateway.
                  </p>
                </div>

                @if (gatewayTargetKind() === 'server') {
                  <div>
                    <label for="gwEndpointUrl" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Endpoint URL <span class="text-state-danger-600">*</span>
                    </label>
                    <input
                      id="gwEndpointUrl"
                      type="url"
                      formControlName="gwEndpointUrl"
                      placeholder="https://your-mcp-server.example.com/mcp"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                    />
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      The external MCP server endpoint the Gateway will call.
                    </p>
                  </div>

                  <!-- Listing mode and credential type -->
                  <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label for="gwListingMode" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Listing mode
                      </label>
                      <select
                        id="gwListingMode"
                        formControlName="gwListingMode"
                        [attr.disabled]="form.get('gwCredentialType')?.value === 'oauth' ? '' : null"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                      >
                        @for (mode of gatewayListingModes; track mode.value) {
                          <option [value]="mode.value">{{ mode.label }}</option>
                        }
                      </select>
                      <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        @if (form.get('gwCredentialType')?.value === 'oauth') {
                          OAuth requires Default listing.
                        } @else {
                          Dynamic resolves tools at call time but disables semantic search.
                        }
                      </p>
                    </div>

                    <div>
                      <label for="gwCredentialType" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Outbound credential
                      </label>
                      <select
                        id="gwCredentialType"
                        formControlName="gwCredentialType"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                      >
                        @for (cred of gatewayCredentialTypes; track cred.value) {
                          <option [value]="cred.value">{{ cred.label }}</option>
                        }
                      </select>
                      <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        How the Gateway authenticates to the target endpoint.
                      </p>
                      @if (showIamRecommendation()) {
                        <p class="mt-1 flex items-start gap-1.5 text-xs/5 text-state-warning-700 dark:text-state-warning-400">
                          <ng-icon name="heroExclamationTriangle" class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                          <span>This looks like an AWS-hosted endpoint (Lambda / API Gateway /
                          AgentCore). It likely requires IAM — pick <strong>Gateway IAM Role
                          (SigV4)</strong>, or the gateway will get a 403 when it lists the
                          target's tools.</span>
                        </p>
                      }
                    </div>
                  </div>

                  <!-- AWS service + region (for gateway IAM role) -->
                  @if (form.get('gwCredentialType')?.value === 'gateway_iam_role') {
                    <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                      <div>
                        <label for="gwAwsService" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                          AWS service <span class="text-state-danger-600">*</span>
                        </label>
                        <input
                          id="gwAwsService"
                          type="text"
                          formControlName="gwAwsService"
                          placeholder="lambda, execute-api, bedrock-agentcore"
                          class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                        />
                        <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                          Auto-detected from the endpoint URL for Lambda / API Gateway /
                          AgentCore hosts. Override only for a custom domain.
                        </p>
                      </div>
                      <div>
                        <label for="gwAwsRegion" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                          AWS region
                        </label>
                        <input
                          id="gwAwsRegion"
                          type="text"
                          formControlName="gwAwsRegion"
                          placeholder="defaults to the gateway's region"
                          class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                        />
                        <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                          Optional — auto-detected from the endpoint URL; AWS defaults it
                          to the gateway's region.
                        </p>
                      </div>
                    </div>

                    @if (isLambdaUrlEndpoint()) {
                      <div>
                        <label for="gwLambdaFunctionName" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                          Lambda function name <span class="text-state-danger-600">*</span>
                        </label>
                        <input
                          id="gwLambdaFunctionName"
                          type="text"
                          formControlName="gwLambdaFunctionName"
                          placeholder="mcp-class-search-dev"
                          class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                        />
                        <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                          The Lambda behind this Function URL. We grant the gateway
                          permission to invoke it at save — no infra change needed.
                          <strong>Same-account only</strong>; a cross-account function is
                          rejected at save (make it public or use a credential provider).
                        </p>
                      </div>
                    }
                  }

                  <!-- Credential provider ARN (for oauth / api_key) -->
                  @if (form.get('gwCredentialType')?.value === 'oauth' || form.get('gwCredentialType')?.value === 'api_key') {
                    <div>
                      <label for="gwCredentialProviderArn" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Credential provider ARN <span class="text-state-danger-600">*</span>
                      </label>
                      <input
                        id="gwCredentialProviderArn"
                        type="text"
                        formControlName="gwCredentialProviderArn"
                        placeholder="arn:aws:bedrock-agentcore:...:token-vault/default/oauth2credentialprovider/..."
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 font-mono text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                      />
                      <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        An existing AgentCore credential provider. Provisioning providers is out of scope here — manage them in
                        <a routerLink="/admin/connectors" class="font-medium text-primary-accessible hover:underline dark:text-primary-accessible-dark">Connectors</a>.
                      </p>
                    </div>
                  }

                  <!-- OAuth scopes (for oauth). Client Credentials is the only grant (#454). -->
                  @if (form.get('gwCredentialType')?.value === 'oauth') {
                    <div>
                      <label for="gwOauthScopes" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        OAuth scopes
                      </label>
                      <input
                        id="gwOauthScopes"
                        type="text"
                        formControlName="gwOauthScopes"
                        placeholder="openid profile email"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                      />
                      <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        Space- or comma-separated. The Gateway signs in as itself with the Client Credentials grant;
                        no user is involved. For a tool that acts as the signed-in user, register it as an
                        MCP External Server instead.
                      </p>
                      @if (legacyGatewayGrantType(); as legacyGrant) {
                        <p class="mt-2 flex items-start gap-1.5 text-xs/5 text-state-warning-700 dark:text-state-warning-400">
                          <ng-icon name="heroExclamationTriangle" class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                          <span>
                            This target was saved with the <code class="font-mono">{{ legacyGrant }}</code> grant, which
                            is no longer supported. Saving switches it to Client Credentials.
                          </span>
                        </p>
                      }
                    </div>
                  }

                  <!-- Gateway tools (per-tool approval flags) -->
                  <div formArrayName="gwTools">
                    <div class="mb-2 flex items-center justify-between">
                      <span class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Tools
                      </span>
                      <div class="flex items-center gap-1">
                        <button
                          type="button"
                          (click)="discoverGatewayTools()"
                          [disabled]="discovering() || !form.get('gwEndpointUrl')?.value"
                          class="inline-flex items-center gap-1 rounded-2xl px-2.5 py-1 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-primary-accessible-dark dark:hover:bg-gray-700 dark:hover:text-primary-50"
                        >
                          {{ discovering() ? 'Discovering…' : 'Discover from server' }}
                        </button>
                        <button
                          type="button"
                          (click)="addGwTool()"
                          class="inline-flex items-center gap-1 rounded-2xl px-2.5 py-1 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark dark:hover:bg-gray-700 dark:hover:text-primary-50"
                        >
                          <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
                          Add Tool
                        </button>
                      </div>
                    </div>
                    @if (discoverError()) {
                      <p class="mb-2 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
                        {{ discoverError() }}
                      </p>
                    }

                    @if (gwToolsArray.length === 0) {
                      <p class="text-xs/5 italic text-gray-500 dark:text-gray-400">
                        Optional. Discover from the server or add tool names manually to attach per-tool approval flags.
                      </p>
                    } @else {
                      <div class="space-y-2">
                        @for (row of gwToolsArray.controls; track row) {
                          <div [formGroupName]="$index" class="flex items-start gap-2 rounded-2xl border border-gray-200 bg-white p-2 dark:border-gray-700 dark:bg-gray-800">
                            <div class="flex-1">
                              <input
                                type="text"
                                formControlName="name"
                                placeholder="tool_name"
                                [attr.aria-label]="'Gateway tool name ' + ($index + 1)"
                                class="block w-full rounded-2xl border border-gray-300 bg-white px-3 py-1.5 font-mono text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                              />
                            </div>
                            <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300">
                              <input
                                type="checkbox"
                                formControlName="needsApproval"
                                class="size-4 rounded border-gray-300 text-state-warning-600 focus:ring-2 focus:ring-state-warning-500 dark:border-gray-600 dark:bg-gray-800"
                              />
                              <span>Needs approval</span>
                            </label>
                            <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300">
                              <input
                                type="checkbox"
                                formControlName="alwaysOn"
                                class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                              />
                              <span>Always on</span>
                            </label>
                            <label class="flex items-center gap-1.5 whitespace-nowrap pt-1.5 text-xs/5 text-gray-700 dark:text-gray-300" title="Only reads. A personal assistant's loop check must be read-only.">
                              <input
                                type="checkbox"
                                formControlName="readOnly"
                                class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                              />
                              <span>Read-only</span>
                              @if (row.get('writes')?.value) {
                                <span class="text-gray-500 dark:text-gray-400">(not with a write)</span>
                              }
                            </label>
                            <button
                              type="button"
                              (click)="removeGwTool($index)"
                              [attr.aria-label]="'Remove gateway tool ' + ($index + 1)"
                              class="flex size-8 shrink-0 items-center justify-center rounded-2xl text-gray-400 hover:bg-state-danger-50 hover:text-state-danger-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-state-danger-500 dark:text-gray-500 dark:hover:bg-state-danger-900/20 dark:hover:text-state-danger-400"
                            >
                              <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                            </button>
                          </div>
                        }
                      </div>
                    }
                    <p class="mt-2 text-xs/5 text-gray-500 dark:text-gray-400">
                      A tool marked Needs approval pauses the chat until the user approves the call.
                    </p>
                  </div>
                } @else {
                  <div class="rounded-2xl border border-gray-200 bg-gray-50 p-4 text-sm/6 text-gray-700 dark:border-gray-700 dark:bg-gray-800/60 dark:text-gray-300">
                    <p>
                      <strong class="font-semibold text-gray-900 dark:text-white">AgentCore Web Search</strong> is an
                      AWS-operated search tool behind the Gateway: no endpoint, no API key, and queries stay inside AWS.
                      The Gateway calls it with its own execution role. Exposes one tool, <code class="font-mono">WebSearch</code>.
                    </p>
                    <p class="mt-2 text-xs/5 text-gray-600 dark:text-gray-400">
                      Billed by AWS at $7 per 1,000 searches. AWS's terms require answers built on its results to keep
                      their source links, so grant it only to agents and roles whose answers cite.
                    </p>
                  </div>

                  <div>
                    <label for="gwConnectorVersion" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Connector version
                    </label>
                    <input
                      id="gwConnectorVersion"
                      type="text"
                      formControlName="gwConnectorVersion"
                      [placeholder]="webSearchDefaultVersion + ' (platform default)'"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500 font-mono"
                    />
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      Pinned on save, so the tool's schema (part of every turn's cached prompt) never changes under you.
                      Leave blank for the platform default.
                    </p>
                  </div>

                  <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label for="gwDomainInclude" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Only search these domains
                      </label>
                      <textarea
                        id="gwDomainInclude"
                        rows="4"
                        formControlName="gwDomainInclude"
                        placeholder="boisestate.edu"
                        aria-describedby="gwDomainIncludeHelp"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500 font-mono"
                      ></textarea>
                      <p id="gwDomainIncludeHelp" class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        Optional. One domain per line; a domain covers its subdomains. Leave empty to search the whole web.
                      </p>
                    </div>
                    <div>
                      <label for="gwDomainExclude" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                        Never return these domains
                      </label>
                      <textarea
                        id="gwDomainExclude"
                        rows="4"
                        formControlName="gwDomainExclude"
                        placeholder="example.com"
                        aria-describedby="gwDomainExcludeHelp"
                        class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500 font-mono"
                      ></textarea>
                      <p id="gwDomainExcludeHelp" class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                        Optional. Applied to every search and hidden from the agent, which can narrow results but never
                        widen them past these lists. Up to 100 each.
                      </p>
                    </div>
                  </div>
                }
              </section>
            }

            <!-- A2A Agent Configuration -->
            @if (selectedProtocol() === 'a2a') {
              <section class="space-y-4 border-t border-gray-200 pt-8 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <ng-icon name="heroUserGroup" class="size-5 text-accent-1-700 dark:text-accent-1-300" aria-hidden="true" />
                  <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">Agent-to-agent configuration</h2>
                </div>

                <!-- Agent URL -->
                <div>
                  <label for="a2aAgentUrl" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Agent URL <span class="text-state-danger-600">*</span>
                  </label>
                  <input
                    id="a2aAgentUrl"
                    type="url"
                    formControlName="a2aAgentUrl"
                    placeholder="https://agent-endpoint.example.com/"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  />
                </div>

                <!-- Agent ID and Auth Row -->
                <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label for="a2aAgentId" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Agent ID
                    </label>
                    <input
                      id="a2aAgentId"
                      type="text"
                      formControlName="a2aAgentId"
                      placeholder="AgentCore Runtime ID (optional)"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                    />
                  </div>

                  <div>
                    <label for="a2aAuthType" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Authentication
                    </label>
                    <select
                      id="a2aAuthType"
                      formControlName="a2aAuthType"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    >
                      @for (auth of a2aAuthTypes; track auth.value) {
                        <option [value]="auth.value">{{ auth.label }}</option>
                      }
                    </select>
                  </div>
                </div>

                <!-- AWS Region (shown for aws-iam or agentcore auth) -->
                @if (form.get('a2aAuthType')?.value === 'aws-iam' || form.get('a2aAuthType')?.value === 'agentcore') {
                  <div>
                    <label for="a2aAwsRegion" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      AWS Region
                    </label>
                    <input
                      id="a2aAwsRegion"
                      type="text"
                      formControlName="a2aAwsRegion"
                      placeholder="us-west-2"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                    />
                  </div>
                }

                <!-- Capabilities -->
                <div>
                  <label for="a2aCapabilities" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Capabilities
                  </label>
                  <textarea
                    id="a2aCapabilities"
                    formControlName="a2aCapabilities"
                    rows="3"
                    placeholder="report_generation&#10;data_analysis&#10;document_creation"
                    class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 font-mono text-sm/6 text-gray-900 placeholder:text-gray-400 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:placeholder:text-gray-500"
                  ></textarea>
                  <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                    One capability per line
                  </p>
                </div>

                <!-- Timeout and Retries -->
                <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label for="a2aTimeoutSeconds" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Timeout (seconds)
                    </label>
                    <input
                      id="a2aTimeoutSeconds"
                      type="number"
                      formControlName="a2aTimeoutSeconds"
                      min="1"
                      max="600"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    />
                  </div>
                  <div>
                    <label for="a2aMaxRetries" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Max Retries
                    </label>
                    <input
                      id="a2aMaxRetries"
                      type="number"
                      formControlName="a2aMaxRetries"
                      min="0"
                      max="10"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    />
                  </div>
                </div>
              </section>
            }

            <!-- Status & Visibility -->
            <section class="space-y-6 border-t border-gray-200 pt-8 dark:border-gray-700">
              <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">Status &amp; visibility</h2>

              <div>
                <label for="status" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                  Status
                </label>
                <select
                  id="status"
                  formControlName="status"
                  class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 sm:max-w-xs dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                >
                  @for (stat of statuses; track stat.value) {
                    <option [value]="stat.value">{{ stat.label }}</option>
                  }
                </select>
              </div>

              <!--
                Retirement metadata. Only meaningful on a non-active tool, so the
                block is hidden while Status is Active rather than sitting there
                inviting a note nobody will ever see. Hidden, NOT disabled: the
                controls keep their values, so flipping Status back and forth
                while drafting does not silently discard what was typed.
                See docs/specs/mcp-server-retirement.md §7.
              -->
              @if (selectedStatus() !== 'active') {
                <div class="space-y-6 rounded-2xl border border-state-warning-200 bg-state-warning-50 p-4 dark:border-state-warning-800 dark:bg-state-warning-900/20">
                  <p class="text-xs/5 text-state-warning-800 dark:text-state-warning-200">
                    A non-active tool keeps working for everyone who already has it — it just
                    can't be newly enabled or bound to an agent. These two fields are what
                    users see in its place, so leaving them blank means the only thing anyone
                    is told is that the tool is going away.
                  </p>

                  <div>
                    <label for="retirementNote" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      What should people use instead?
                    </label>
                    <input
                      id="retirementNote"
                      type="text"
                      formControlName="retirementNote"
                      maxlength="300"
                      placeholder="Replaced by Canvas for Faculty"
                      class="mt-1 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    />
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      One sentence, shown wherever this tool appears. "No replacement — contact
                      OIT" is a perfectly good answer; saying nothing is not.
                    </p>
                  </div>

                  <div>
                    <label for="retiresOn" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                      Stops working on
                    </label>
                    <input
                      id="retiresOn"
                      type="date"
                      formControlName="retiresOn"
                      class="mt-1 block rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 sm:max-w-xs dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    />
                    <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                      The day access is revoked and agents bound to this tool start failing.
                      Advisory — nothing happens automatically on this date.
                    </p>
                  </div>
                </div>
              }

              <div>
                <label class="flex items-center gap-3">
                  <input
                    type="checkbox"
                    formControlName="isPublic"
                    class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                  />
                  <span class="text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Public tool
                  </span>
                </label>
                <p class="ml-7 mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                  Available to all authenticated users.
                </p>
              </div>

              <div>
                <label class="flex items-center gap-3">
                  <input
                    type="checkbox"
                    formControlName="voiceAvailable"
                    data-testid="tool-voice-available"
                    class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                  />
                  <span class="text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                    Available in voice mode
                  </span>
                </label>
                <p class="ml-7 mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                  Voice conversations only use tools marked here. Mark a tool only if it usually
                  answers in under a second and its result makes sense read aloud: voice goes
                  silent after a slow tool, and charts or documents do nothing for a listener.
                </p>
              </div>

              <fieldset>
                <legend class="text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                  Availability in the tool picker
                </legend>
                <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">
                  Applies only to users whose roles already grant this tool —
                  this never grants access on its own.
                </p>
                <div class="mt-3 space-y-2">
                  @for (option of enablementOptions; track option.value) {
                    <label
                      class="flex cursor-pointer items-start gap-3 rounded-2xl border border-gray-300 p-3 has-[:checked]:border-primary-500 has-[:checked]:bg-primary-50 dark:border-gray-600 dark:has-[:checked]:bg-primary-900/20"
                    >
                      <input
                        type="radio"
                        formControlName="toolEnablement"
                        [value]="option.value"
                        class="mt-1 size-4 border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                      />
                      <span>
                        <span class="block text-sm/6 font-medium text-gray-900 dark:text-white">
                          {{ option.label }}
                        </span>
                        <span class="block text-xs/5 text-gray-500 dark:text-gray-400">
                          {{ option.hint }}
                        </span>
                      </span>
                    </label>
                  }
                </div>

                @if (isAlwaysOn()) {
                  <!--
                    Cost, stated where the decision is made. An always-on tool's
                    schema is in the cacheable toolConfig for every granted user,
                    on every turn, for the life of every session.
                  -->
                  <p class="mt-3 rounded-2xl border border-gray-200 bg-gray-50 p-3 text-xs/5 text-gray-600 dark:border-gray-700 dark:bg-gray-800/50 dark:text-gray-400">
                    Always-on tools are sent to the model on every turn of every
                    conversation — not just the turns that use them. Pin tools
                    that earn that, and prefer pinning individual tools of a
                    server over the whole server.
                  </p>

                  @if (!hasGrantingRole()) {
                    <p class="mt-3 rounded-2xl border border-state-warning-200 bg-state-warning-50 p-3 text-xs/5 text-state-warning-800 dark:border-state-warning-800 dark:bg-state-warning-900/20 dark:text-state-warning-200">
                      <strong>No role grants this tool yet.</strong> Always-on
                      enables, it never grants — so until a role lists this tool
                      in its granted tools (or the tool is public), pinning it
                      reaches nobody.
                    </p>
                  }

                  @if (alwaysOnServerToolCount() > 1) {
                    <div class="mt-3 rounded-2xl border border-state-warning-200 bg-state-warning-50 p-3 dark:border-state-warning-800 dark:bg-state-warning-900/20">
                      <p class="text-xs/5 text-state-warning-800 dark:text-state-warning-200">
                        This pins <strong>all {{ alwaysOnServerToolCount() }} tools</strong>
                        of this server for every granted user. To pin only the
                        ones that matter, leave this on
                        &ldquo;{{ defaultOnLabel }}&rdquo; and mark individual
                        tools always-on in the server's tool list instead.
                      </p>
                      <p class="mt-1 text-xs/5 text-state-warning-700 dark:text-state-warning-300">
                        Each pinned tool's schema is sent to the model on every
                        turn of every conversation, for every user whose roles
                        grant this server.
                      </p>
                      <label class="mt-2 flex items-center gap-2">
                        <input
                          type="checkbox"
                          formControlName="acknowledgeAlwaysOnServer"
                          class="size-4 rounded border-gray-300 text-primary-600 focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800"
                        />
                        <span class="text-xs/5 font-medium text-state-warning-800 dark:text-state-warning-200">
                          I understand this pins all {{ alwaysOnServerToolCount() }} of
                          this server's tools.
                        </span>
                      </label>
                    </div>
                  }
                }
              </fieldset>
            </section>

            <!-- Form Actions -->
            <div class="flex flex-col gap-4 border-t border-gray-200 pt-6 dark:border-gray-700">
              @if (error()) {
                <div class="rounded-2xl border border-state-danger-200 bg-state-danger-50 p-4 text-sm/6 text-state-danger-800 dark:border-state-danger-800 dark:bg-state-danger-900/20 dark:text-state-danger-200">
                  {{ error() }}
                </div>
              }

              @if (needsAlwaysOnServerAck()) {
                <div class="rounded-2xl border border-state-warning-200 bg-state-warning-50 p-4 text-sm/6 text-state-warning-800 dark:border-state-warning-800 dark:bg-state-warning-900/20 dark:text-state-warning-200">
                  Confirm you understand what marking this whole server always-on
                  pins, above, before saving.
                </div>
              }

              @if (form.invalid) {
                <div class="rounded-2xl border border-state-warning-200 bg-state-warning-50 p-4 dark:border-state-warning-800 dark:bg-state-warning-900/20">
                  <p class="text-sm/6 font-medium text-state-warning-800 dark:text-state-warning-200">
                    Please fix the following before saving:
                  </p>
                  <ul class="mt-1 list-inside list-disc text-sm/6 text-state-warning-700 dark:text-state-warning-300">
                    @if (form.get('toolId')?.invalid && !isEditMode()) {
                      <li>Tool ID is required (3-50 chars, lowercase, numbers, underscores)</li>
                    }
                    @if (form.get('displayName')?.invalid) {
                      <li>Display name is required (1-100 characters)</li>
                    }
                    @if (form.get('description')?.invalid) {
                      <li>Description is required (max 500 characters)</li>
                    }
                  </ul>
                </div>
              }

              <div class="flex gap-2">
                <button
                  type="submit"
                  [disabled]="form.invalid || needsAlwaysOnServerAck() || saving()"
                  class="inline-flex items-center justify-center rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:hover:brightness-110"
                >
                  {{ saving() ? 'Saving…' : (isEditMode() ? 'Update Tool' : 'Create Tool') }}
                </button>
                <a
                  routerLink="/admin/tools"
                  class="inline-flex items-center justify-center rounded-2xl px-4 py-2 text-sm/6 font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-500 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
                >
                  Cancel
                </a>
              </div>
            </div>
          </form>
        }
      </div>
    </div>
  `,
})
export class ToolFormPage implements OnInit {
  private fb = inject(FormBuilder);
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  private adminToolService = inject(AdminToolService);
  private connectorsService = inject(ConnectorsService);
  protected readonly features = inject(FEATURES);

  readonly categories = TOOL_CATEGORIES;
  readonly protocols = TOOL_PROTOCOLS;
  readonly statuses = TOOL_STATUSES;
  readonly mcpTransports = MCP_TRANSPORTS;
  readonly mcpAuthTypes = MCP_AUTH_TYPES;
  readonly a2aAuthTypes = A2A_AUTH_TYPES;
  readonly gatewayListingModes = GATEWAY_LISTING_MODES;
  readonly gatewayCredentialTypes = GATEWAY_CREDENTIAL_TYPES;
  /**
   * The grant a loaded OAuth Gateway target was saved with, when it is one that
   * can no longer be saved (#454). Drives the "saving switches it" warning.
   */
  readonly legacyGatewayGrantType = signal<string | null>(null);

  loading = signal(false);
  saving = signal(false);
  error = signal<string | null>(null);
  toolId = signal<string | null>(null);
  discovering = signal(false);
  discoverError = signal<string | null>(null);

  // Last values auto-derived from the Gateway endpoint URL. We only overwrite
  // the AWS service/region controls while they still hold what we derived (i.e.
  // the admin hasn't hand-edited or a load hasn't supplied a value), so manual
  // overrides and loaded config are never clobbered. See syncDerivedAwsFields.
  private lastDerivedAwsService = '';
  private lastDerivedAwsRegion = '';

  readonly isEditMode = computed(() => !!this.toolId());
  readonly selectedProtocol = signal<ToolProtocol>('local');
  /**
   * Mirrors the Status control, so the retirement block can appear the moment an
   * admin picks a non-active status. Kept as a signal rather than read off
   * `form.controls` in the template for the same reason `selectedProtocol` is:
   * `fb.group` yields an index-signature type that the template compiler
   * rejects, and `form.get('status')?.value` is not reactive.
   */
  readonly selectedStatus = signal<string>('active');
  /** Mirrors the Target type control (same reason as `selectedProtocol`). */
  readonly gatewayTargetKind = signal<GatewayTargetKind>('server');
  readonly webSearchDefaultVersion = WEB_SEARCH_DEFAULT_VERSION;
  readonly gatewayTargetKinds: { value: GatewayTargetKind; label: string; description: string }[] = [
    { value: 'server', label: 'External MCP server', description: 'An MCP server you deploy, called at its endpoint' },
    { value: 'web-search', label: 'AgentCore Web Search', description: 'Managed web search from AWS — nothing to deploy' },
  ];

  /** Available connectors for dropdown */
  readonly oauthProviders = computed(() => this.connectorsService.getEnabledConnectors());

  form: FormGroup = this.fb.group({
    toolId: ['', [Validators.required, Validators.pattern(/^[a-z][a-z0-9_]{2,49}$/)]],
    displayName: ['', [Validators.required, Validators.minLength(1), Validators.maxLength(100)]],
    description: ['', [Validators.required, Validators.maxLength(500)]],
    category: ['utility'],
    protocol: ['local'],
    status: ['active'],
    retirementNote: [''],
    retiresOn: [''],
    isPublic: [false],
    // #625: off by default — a tool runs in voice only when an admin says it suits voice.
    voiceAvailable: [false],
    // One control for what the backend still stores as two booleans, so the
    // incoherent pair (off by default + always on) cannot be produced here.
    toolEnablement: ['user_choice' as ToolEnablement],
    // Ticked by the admin to confirm they understand an always-on MCP server
    // pins EVERY one of its tools. Only gates the MCP-server case.
    acknowledgeAlwaysOnServer: [false],
    requiresOauthProvider: [''],
    forwardAuthToken: [false],
    tokenExchangeAudience: [''],
    // MCP External Server configuration
    mcpServerUrl: [''],
    mcpTransport: ['streamable-http'],
    mcpAuthType: ['aws-iam'],
    mcpAwsRegion: [''],
    mcpApiKeyHeader: [''],
    mcpSecretArn: [''],
    mcpHeaders: this.fb.array([] as FormGroup[]),
    mcpTools: this.fb.array([] as FormGroup[]),
    mcpHealthCheckEnabled: [false],
    mcpElicitationEnabled: [false],
    // A2A Agent configuration
    a2aAgentUrl: [''],
    a2aAgentId: [''],
    a2aAuthType: ['agentcore'],
    a2aAwsRegion: [''],
    a2aSecretArn: [''],
    a2aCapabilities: [''],
    a2aTimeoutSeconds: [120],
    a2aMaxRetries: [3],
    // MCP Gateway target configuration (protocol 'mcp')
    gwTargetName: [''],
    gwEndpointUrl: [''],
    gwListingMode: ['default'],
    gwCredentialType: ['none'],
    gwCredentialProviderArn: [''],
    gwAwsService: [''],
    gwAwsRegion: [''],
    gwLambdaFunctionName: [''],
    gwOauthScopes: [''],
    gwTools: this.fb.array([] as FormGroup[]),
    // 'server' = external MCP server; otherwise a built-in connector id.
    gwTargetKind: ['server' as GatewayTargetKind],
    gwConnectorVersion: [''],
    gwDomainInclude: [''],
    gwDomainExclude: [''],
  });

  constructor() {
    // Track protocol changes to show/hide configuration sections
    effect(() => {
      const protocol = this.form.get('protocol')?.value;
      if (protocol) {
        this.selectedProtocol.set(protocol);
      }
    });
  }

  getProtocolDescription(protocol: ToolProtocol | null): string {
    if (!protocol) return '';
    const found = this.protocols.find(p => p.value === protocol);
    return found?.description || '';
  }

  /** The three-way the form binds to, in the order an admin escalates through. */
  readonly enablementOptions: ReadonlyArray<{
    value: ToolEnablement;
    label: string;
    hint: string;
  }> = [
    {
      value: 'user_choice',
      label: 'Off by default',
      hint: 'Users turn it on themselves in the tool picker.',
    },
    {
      value: 'default_on',
      label: 'On by default',
      hint: 'On the first time a user sees it. They can turn it off.',
    },
    {
      value: 'always_on',
      label: 'Always on',
      hint: 'Pinned on for every granted user. They cannot turn it off.',
    },
  ];

  readonly defaultOnLabel = 'On by default';

  /** AppRoles that grant this tool, as loaded. Empty in create mode. */
  private readonly allowedAppRoles = signal<string[]>([]);

  isAlwaysOn(): boolean {
    return this.form.get('toolEnablement')?.value === 'always_on';
  }

  /**
   * Whether anything would actually receive this tool. `isPublic` reaches every
   * authenticated user, so it counts as a grant here — matching the backend,
   * where the grant set is the role grant UNION the public tools.
   */
  hasGrantingRole(): boolean {
    return this.form.get('isPublic')?.value === true || this.allowedAppRoles().length > 0;
  }

  /**
   * How many tools marking THIS record always-on would pin. Non-zero only for
   * a server with a curated tool list — a single local tool pins one thing and
   * needs no warning.
   */
  alwaysOnServerToolCount(): number {
    if (!this.isAlwaysOn()) return 0;
    return this.mcpToolsArray.length + this.gwToolsArray.length;
  }

  /**
   * Blocks save until the admin confirms what pinning a whole server does.
   *
   * Only for a server with MORE THAN ONE tool. The gate exists to prevent
   * "I meant to pin one tool and pinned thirty"; a single-tool server holds no
   * such surprise, and gating it produced a confirmation that read
   * "I understand this pins all 1 tools" — noise plus a grammar bug, for a
   * decision the admin had already made explicitly.
   */
  needsAlwaysOnServerAck(): boolean {
    return (
      this.alwaysOnServerToolCount() > 1 &&
      this.form.get('acknowledgeAlwaysOnServer')?.value !== true
    );
  }

  get mcpToolsArray(): FormArray<FormGroup> {
    return this.form.get('mcpTools') as FormArray<FormGroup>;
  }

  private buildMcpToolRow(entry?: MCPToolEntry): FormGroup {
    return this.fb.group({
      name: [entry?.name ?? '', [Validators.required]],
      needsApproval: [entry?.needsApproval ?? false],
      alwaysOn: [entry?.alwaysOn ?? false],
      // A tool is never both read-only and a write (the catalog refuses it), so a row
      // marked as a write offers Read-only disabled and says why.
      readOnly: [{ value: !entry?.writes && (entry?.readOnly ?? false), disabled: !!entry?.writes }],
      // Not edited here, but carried so a save never clears it.
      writes: [entry?.writes ?? false],
      description: [entry?.description ?? ''],
    });
  }

  addMcpTool(): void {
    this.mcpToolsArray.push(this.buildMcpToolRow());
  }

  removeMcpTool(index: number): void {
    this.mcpToolsArray.removeAt(index);
  }

  get mcpHeadersArray(): FormArray<FormGroup> {
    return this.form.get('mcpHeaders') as FormArray<FormGroup>;
  }

  readonly maxCustomHeaders = MAX_CUSTOM_HEADERS;

  private buildMcpHeaderRow(name = '', value = ''): FormGroup {
    return this.fb.group({
      name: [name, [Validators.required, Validators.pattern(HEADER_NAME_PATTERN), reservedHeaderValidator]],
      value: [value, [Validators.required]],
    });
  }

  addMcpHeader(): void {
    this.mcpHeadersArray.push(this.buildMcpHeaderRow());
  }

  removeMcpHeader(index: number): void {
    this.mcpHeadersArray.removeAt(index);
  }

  /** The trimmed name when it is one the backend refuses, else null. */
  reservedHeaderName(name: string | null | undefined): string | null {
    const trimmed = (name ?? '').trim();
    return isReservedHeaderName(trimmed) ? trimmed : null;
  }

  /** The header rows as the backend's `customHeaders` map (blank names dropped). */
  private mcpCustomHeaders(): Record<string, string> {
    const headers: Record<string, string> = {};
    for (const ctrl of this.mcpHeadersArray.controls) {
      const name = (ctrl.get('name')?.value ?? '').trim();
      if (name) {
        headers[name] = (ctrl.get('value')?.value ?? '').trim();
      }
    }
    return headers;
  }

  get gwToolsArray(): FormArray<FormGroup> {
    return this.form.get('gwTools') as FormArray<FormGroup>;
  }

  addGwTool(): void {
    this.gwToolsArray.push(this.buildMcpToolRow());
  }

  removeGwTool(index: number): void {
    this.gwToolsArray.removeAt(index);
  }

  async discoverMcpTools(): Promise<void> {
    const formValue = this.form.getRawValue();
    if (!formValue.mcpServerUrl) {
      return;
    }

    this.discovering.set(true);
    this.discoverError.set(null);
    try {
      const response = await this.adminToolService.discoverMCPTools({
        serverUrl: formValue.mcpServerUrl,
        transport: formValue.mcpTransport,
        authType: formValue.mcpAuthType,
        awsRegion: formValue.mcpAwsRegion || null,
        apiKeyHeader: formValue.mcpApiKeyHeader || null,
        secretArn: formValue.mcpSecretArn || null,
        customHeaders: this.mcpCustomHeaders(),
        forwardAuthToken: formValue.forwardAuthToken || false,
        tokenExchangeAudience: formValue.tokenExchangeAudience || null,
        requiresOauthProvider: formValue.requiresOauthProvider || null,
        elicitationEnabled: !!formValue.mcpElicitationEnabled,
      });

      // Merge: keep existing rows (and their needsApproval flag), append any
      // newly-discovered names. Update descriptions on existing rows when the
      // server returned one and the row is empty.
      const existingByName = new Map<string, FormGroup>();
      for (const ctrl of this.mcpToolsArray.controls) {
        const name = (ctrl.get('name')?.value ?? '').trim();
        if (name) {
          existingByName.set(name, ctrl);
        }
      }

      for (const tool of response.tools) {
        const existing = existingByName.get(tool.name);
        if (existing) {
          if (tool.description && !existing.get('description')?.value) {
            existing.get('description')?.setValue(tool.description);
          }
        } else {
          this.mcpToolsArray.push(this.buildMcpToolRow({
            name: tool.name,
            needsApproval: false,
            description: tool.description ?? null,
          }));
        }
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Discovery failed.';
      this.discoverError.set(message);
    } finally {
      this.discovering.set(false);
    }
  }

  /**
   * Discover the tools exposed by a Gateway target's MCP endpoint, by
   * connecting to it directly (admin-side) via the same /discover endpoint
   * used for mcp_external. The Gateway's outbound credential type maps to the
   * direct-connection auth: a gateway-IAM-role target is SigV4-protected, so
   * we sign with aws-iam; otherwise we attempt an unauthenticated list (OAuth /
   * API-key endpoints can't be discovered admin-side — the server's error is
   * surfaced, and the admin can add tool names by hand).
   */
  /**
   * Auto-populate the AWS service + region for a Gateway IAM-role target from
   * the endpoint URL. Both are mechanically derivable from a Lambda Function
   * URL / API Gateway / AgentCore Gateway host, so the admin shouldn't have to
   * type them — the fields stay editable as overrides. We only overwrite a
   * field while it still equals the value we last derived, so a hand-edited
   * override (or a value loaded in edit mode) is preserved.
   */
  /**
   * Recommend the IAM outbound credential when the endpoint is an AWS-hosted
   * host (Lambda URL / API Gateway / AgentCore) but the admin left the credential
   * as "None". Such endpoints almost always require SigV4, so "None" would make
   * the gateway 403 when it lists the target's tools. URL-pattern heuristic only
   * — a definitive AuthType check would need a backend probe (a later preflight).
   */
  showIamRecommendation(): boolean {
    const cred = this.form.get('gwCredentialType')?.value;
    const url = this.form.get('gwEndpointUrl')?.value ?? '';
    return cred === 'none' && detectAwsServiceFromUrl(url) !== '';
  }

  /**
   * True when the endpoint is a Lambda Function URL — the only case that needs
   * the function name, so the platform can grant the gateway role invoke on it
   * at registration.
   */
  isLambdaUrlEndpoint(): boolean {
    return detectAwsServiceFromUrl(this.form.get('gwEndpointUrl')?.value ?? '') === 'lambda';
  }

  private syncDerivedAwsFields(): void {
    if (this.form.get('gwCredentialType')?.value !== 'gateway_iam_role') {
      return;
    }
    const url = this.form.get('gwEndpointUrl')?.value ?? '';

    const service = detectAwsServiceFromUrl(url);
    const serviceCtrl = this.form.get('gwAwsService');
    if (service && (serviceCtrl?.value ?? '') === this.lastDerivedAwsService) {
      serviceCtrl?.setValue(service);
      this.lastDerivedAwsService = service;
    }

    const region = extractAwsRegionFromUrl(url);
    const regionCtrl = this.form.get('gwAwsRegion');
    if (region && (regionCtrl?.value ?? '') === this.lastDerivedAwsRegion) {
      regionCtrl?.setValue(region);
      this.lastDerivedAwsRegion = region;
    }
  }

  async discoverGatewayTools(): Promise<void> {
    const formValue = this.form.getRawValue();
    if (!formValue.gwEndpointUrl) {
      return;
    }

    this.discovering.set(true);
    this.discoverError.set(null);
    try {
      const authType = formValue.gwCredentialType === 'gateway_iam_role' ? 'aws-iam' : 'none';
      const response = await this.adminToolService.discoverMCPTools({
        serverUrl: formValue.gwEndpointUrl,
        transport: 'streamable-http',
        authType,
        awsRegion: null,
        apiKeyHeader: null,
        secretArn: null,
      });

      // Merge: keep existing rows (and their needsApproval flag), append any
      // newly-discovered names. Mirrors discoverMcpTools.
      const existingByName = new Map<string, FormGroup>();
      for (const ctrl of this.gwToolsArray.controls) {
        const name = (ctrl.get('name')?.value ?? '').trim();
        if (name) {
          existingByName.set(name, ctrl);
        }
      }

      for (const tool of response.tools) {
        const existing = existingByName.get(tool.name);
        if (existing) {
          if (tool.description && !existing.get('description')?.value) {
            existing.get('description')?.setValue(tool.description);
          }
        } else {
          this.gwToolsArray.push(this.buildMcpToolRow({
            name: tool.name,
            needsApproval: false,
            description: tool.description ?? null,
          }));
        }
      }
    } catch (err: unknown) {
      const detail =
        err instanceof HttpErrorResponse && err.error && typeof err.error === 'object' && 'detail' in err.error
          ? String((err.error as { detail: unknown }).detail)
          : err instanceof Error
            ? err.message
            : 'Discovery failed.';
      this.discoverError.set(detail);
    } finally {
      this.discovering.set(false);
    }
  }

  /**
   * Fill the catalog fields an admin would otherwise type for Web Search —
   * only the empty ones, so nothing they already entered is overwritten.
   */
  private applyWebSearchPreset(): void {
    const preset = WEB_SEARCH_CONNECTOR_PRESET;
    const fill: Record<string, string> = {};
    for (const [control, value] of [
      ['gwTargetName', preset.targetName],
      ['toolId', preset.toolId],
      ['displayName', preset.displayName],
      ['description', preset.description],
    ] as const) {
      if (!this.form.get(control)?.value) {
        fill[control] = value;
      }
    }
    if (this.form.get('category')?.value === 'utility') {
      fill['category'] = preset.category;
    }
    this.form.patchValue(fill);
  }

  async ngOnInit(): Promise<void> {
    // Listen for protocol changes to update the signal
    this.form.get('protocol')?.valueChanges.subscribe(value => {
      this.selectedProtocol.set(value);
    });

    this.form.get('status')?.valueChanges.subscribe(value => {
      this.selectedStatus.set(value ?? 'active');
    });

    this.form.get('gwTargetKind')?.valueChanges.subscribe((kind: GatewayTargetKind) => {
      this.gatewayTargetKind.set(kind);
      if (kind === 'web-search' && !this.isEditMode()) {
        this.applyWebSearchPreset();
      }
    });

    // Mutual exclusivity across the three per-user auth modes. All three put a
    // credential in the Authorization header and there is only one, so selecting
    // any clears the others. The backend enforces this too (tools service
    // _validate_auth_config); this just avoids submitting a request that 400s.
    this.form.get('forwardAuthToken')?.valueChanges.subscribe(checked => {
      if (checked) {
        if (this.form.get('requiresOauthProvider')?.value) {
          this.form.get('requiresOauthProvider')?.setValue('');
        }
        if (this.form.get('tokenExchangeAudience')?.value) {
          this.form.get('tokenExchangeAudience')?.setValue('');
        }
      }
    });
    this.form.get('requiresOauthProvider')?.valueChanges.subscribe(value => {
      if (value) {
        if (this.form.get('forwardAuthToken')?.value) {
          this.form.get('forwardAuthToken')?.setValue(false);
        }
        if (this.form.get('tokenExchangeAudience')?.value) {
          this.form.get('tokenExchangeAudience')?.setValue('');
        }
      }
    });
    this.form.get('tokenExchangeAudience')?.valueChanges.subscribe(value => {
      if (value) {
        if (this.form.get('forwardAuthToken')?.value) {
          this.form.get('forwardAuthToken')?.setValue(false);
        }
        if (this.form.get('requiresOauthProvider')?.value) {
          this.form.get('requiresOauthProvider')?.setValue('');
        }
      }
    });

    // Co-gating: OAuth (3LO) targets require DEFAULT listing — DYNAMIC disables
    // 3LO and semantic search. Force it so the backend doesn't 400.
    this.form.get('gwCredentialType')?.valueChanges.subscribe(value => {
      if (value === 'oauth' && this.form.get('gwListingMode')?.value !== 'default') {
        this.form.get('gwListingMode')?.setValue('default');
      }
      // Populate AWS service/region as soon as the admin picks IAM role, so the
      // fields aren't blank when their panel first appears.
      this.syncDerivedAwsFields();
    });

    // Auto-derive the IAM service/region from the endpoint host as it's typed.
    this.form.get('gwEndpointUrl')?.valueChanges.subscribe(() => {
      this.syncDerivedAwsFields();
    });

    const id = this.route.snapshot.paramMap.get('toolId');
    if (id) {
      this.toolId.set(id);
      await this.loadTool(id);
    }
  }

  async loadTool(toolId: string): Promise<void> {
    this.loading.set(true);
    try {
      const tool = await this.adminToolService.fetchTool(toolId);

      // Basic fields
      this.form.patchValue({
        toolId: tool.toolId,
        displayName: tool.displayName,
        description: tool.description,
        category: tool.category,
        protocol: tool.protocol,
        status: tool.status,
        retirementNote: tool.retirementNote ?? '',
        retiresOn: tool.retiresOn ?? '',
        isPublic: tool.isPublic,
        voiceAvailable: tool.voiceAvailable ?? false,
        toolEnablement: toolEnablementOf(tool),
        // An already-saved always-on server was acknowledged when it was set;
        // don't re-prompt on every edit of an unrelated field.
        acknowledgeAlwaysOnServer: !!tool.alwaysOn,
        requiresOauthProvider: tool.requiresOauthProvider || '',
        forwardAuthToken: tool.forwardAuthToken || false,
        tokenExchangeAudience: tool.tokenExchangeAudience || '',
      });

      // Update protocol signal
      this.selectedProtocol.set(tool.protocol);
      this.selectedStatus.set(tool.status);
      // Drives the "nothing grants this yet" warning on the always-on option.
      this.allowedAppRoles.set(tool.allowedAppRoles ?? []);

      // MCP configuration
      if (tool.mcpConfig) {
        this.form.patchValue({
          mcpServerUrl: tool.mcpConfig.serverUrl,
          mcpTransport: tool.mcpConfig.transport,
          mcpAuthType: tool.mcpConfig.authType,
          mcpAwsRegion: tool.mcpConfig.awsRegion || '',
          mcpApiKeyHeader: tool.mcpConfig.apiKeyHeader || '',
          mcpSecretArn: tool.mcpConfig.secretArn || '',
          mcpHealthCheckEnabled: tool.mcpConfig.healthCheckEnabled,
          mcpElicitationEnabled: tool.mcpConfig.elicitationEnabled ?? false,
        });
        this.mcpHeadersArray.clear();
        for (const [name, value] of Object.entries(tool.mcpConfig.customHeaders ?? {})) {
          this.mcpHeadersArray.push(this.buildMcpHeaderRow(name, value));
        }
        this.mcpToolsArray.clear();
        for (const entry of tool.mcpConfig.tools) {
          this.mcpToolsArray.push(this.buildMcpToolRow(entry));
        }
      }

      // A2A configuration
      if (tool.a2aConfig) {
        this.form.patchValue({
          a2aAgentUrl: tool.a2aConfig.agentUrl,
          a2aAgentId: tool.a2aConfig.agentId || '',
          a2aAuthType: tool.a2aConfig.authType,
          a2aAwsRegion: tool.a2aConfig.awsRegion || '',
          a2aSecretArn: tool.a2aConfig.secretArn || '',
          a2aCapabilities: tool.a2aConfig.capabilities.join('\n'),
          a2aTimeoutSeconds: tool.a2aConfig.timeoutSeconds,
          a2aMaxRetries: tool.a2aConfig.maxRetries,
        });
      }

      // MCP Gateway target configuration
      if (tool.mcpGatewayConfig) {
        const connectorId = tool.mcpGatewayConfig.connectorId;
        this.form.patchValue({
          gwTargetKind: (connectorId ?? 'server') as GatewayTargetKind,
          gwConnectorVersion: tool.mcpGatewayConfig.connectorVersion || '',
          gwDomainInclude: (tool.mcpGatewayConfig.domainInclude ?? []).join('\n'),
          gwDomainExclude: (tool.mcpGatewayConfig.domainExclude ?? []).join('\n'),
          gwTargetName: tool.mcpGatewayConfig.targetName,
          gwEndpointUrl: tool.mcpGatewayConfig.endpointUrl,
          gwListingMode: tool.mcpGatewayConfig.listingMode,
          gwCredentialType: tool.mcpGatewayConfig.credentialType,
          gwCredentialProviderArn: tool.mcpGatewayConfig.credentialProviderArn || '',
          gwAwsService: tool.mcpGatewayConfig.awsService || '',
          gwAwsRegion: tool.mcpGatewayConfig.awsRegion || '',
          gwLambdaFunctionName: tool.mcpGatewayConfig.lambdaFunctionName || '',
          gwOauthScopes: (tool.mcpGatewayConfig.oauthScopes || []).join(' '),
        });
        this.legacyGatewayGrantType.set(
          tool.mcpGatewayConfig.credentialType === 'oauth' &&
            tool.mcpGatewayConfig.grantType !== GATEWAY_SUPPORTED_OAUTH_GRANT_TYPE
            ? tool.mcpGatewayConfig.grantType
            : null,
        );
        this.gwToolsArray.clear();
        for (const entry of tool.mcpGatewayConfig.tools) {
          this.gwToolsArray.push(this.buildMcpToolRow(entry));
        }
        // An existing target's type is fixed: AWS can't turn a server target
        // into a connector in place, and the backend refuses the update.
        this.gatewayTargetKind.set((connectorId ?? 'server') as GatewayTargetKind);
        this.form.get('gwTargetKind')?.disable({ emitEvent: false });
      }

      // Disable toolId in edit mode
      this.form.get('toolId')?.disable();
    } catch (err: unknown) {
      console.error('Error loading tool:', err);
      this.error.set('Failed to load tool.');
    } finally {
      this.loading.set(false);
    }
  }

  async onSubmit(): Promise<void> {
    if (this.form.invalid || this.needsAlwaysOnServerAck()) return;

    this.saving.set(true);
    this.error.set(null);

    try {
      const formValue = this.form.getRawValue();

      // Build MCP config if protocol is mcp_external
      let mcpConfig: MCPServerConfig | undefined;
      if (formValue.protocol === 'mcp_external' && formValue.mcpServerUrl) {
        const mcpTools: MCPToolEntry[] = (formValue.mcpTools ?? [])
          .map((row: MCPToolRowValue) => toolEntryOf(row))
          .filter((row: MCPToolEntry) => row.name.length > 0);

        mcpConfig = {
          serverUrl: formValue.mcpServerUrl,
          transport: formValue.mcpTransport,
          authType: formValue.mcpAuthType,
          awsRegion: formValue.mcpAwsRegion || null,
          apiKeyHeader: formValue.mcpApiKeyHeader || null,
          secretArn: formValue.mcpSecretArn || null,
          customHeaders: this.mcpCustomHeaders(),
          tools: mcpTools,
          healthCheckEnabled: formValue.mcpHealthCheckEnabled,
          healthCheckIntervalSeconds: 300,
          // Saved whatever the SPA flag says, so an edit made while the toggle
          // is hidden keeps the row's setting rather than clearing it.
          elicitationEnabled: !!formValue.mcpElicitationEnabled,
        };
      }

      // Build A2A config if protocol is a2a
      let a2aConfig: A2AAgentConfig | undefined;
      if (formValue.protocol === 'a2a' && formValue.a2aAgentUrl) {
        a2aConfig = {
          agentUrl: formValue.a2aAgentUrl,
          agentId: formValue.a2aAgentId || null,
          authType: formValue.a2aAuthType,
          awsRegion: formValue.a2aAwsRegion || null,
          secretArn: formValue.a2aSecretArn || null,
          capabilities: formValue.a2aCapabilities ? formValue.a2aCapabilities.split('\n').map((c: string) => c.trim()).filter((c: string) => c) : [],
          timeoutSeconds: formValue.a2aTimeoutSeconds,
          maxRetries: formValue.a2aMaxRetries,
        };
      }

      // Build Gateway target config if protocol is mcp
      let mcpGatewayConfig: MCPGatewayConfig | undefined;
      // getRawValue: the target type is disabled in edit mode, and a disabled
      // control drops out of `value`.
      const targetKind: GatewayTargetKind = this.form.getRawValue().gwTargetKind;
      if (formValue.protocol === 'mcp' && targetKind !== 'server' && formValue.gwTargetName) {
        mcpGatewayConfig = {
          targetName: formValue.gwTargetName,
          endpointUrl: '',
          connectorId: targetKind,
          connectorVersion: formValue.gwConnectorVersion?.trim() || null,
          domainInclude: parseDomainList(formValue.gwDomainInclude),
          domainExclude: parseDomainList(formValue.gwDomainExclude),
          // The backend fixes these for a connector; sent only to satisfy the
          // shared request shape.
          listingMode: 'default',
          credentialType: 'gateway_iam_role',
          oauthScopes: [],
          grantType: GATEWAY_SUPPORTED_OAUTH_GRANT_TYPE,
          customParameters: null,
          // Keep any per-tool flags a loaded row carried; empty lets the
          // backend fill in the connector's one tool.
          tools: (this.gwToolsArray.getRawValue() as MCPToolEntry[]).filter(row => row.name),
        };
      } else if (formValue.protocol === 'mcp' && formValue.gwTargetName && formValue.gwEndpointUrl) {
        const gwTools: MCPToolEntry[] = (formValue.gwTools ?? [])
          .map((row: MCPToolRowValue) => toolEntryOf(row))
          .filter((row: MCPToolEntry) => row.name.length > 0);

        const credentialType = formValue.gwCredentialType;
        const isOauth = credentialType === 'oauth';
        const isIam = credentialType === 'gateway_iam_role';
        mcpGatewayConfig = {
          targetName: formValue.gwTargetName,
          endpointUrl: formValue.gwEndpointUrl,
          listingMode: formValue.gwListingMode,
          credentialType,
          // ARN only applies to oauth / api_key.
          credentialProviderArn:
            isOauth || credentialType === 'api_key' ? (formValue.gwCredentialProviderArn || null) : null,
          // IAM role signs SigV4 against an AWS service. Both are normally
          // auto-derived from the endpoint host into the form; fall back to
          // deriving here so a blank field still saves a valid config.
          awsService: isIam
            ? (formValue.gwAwsService || detectAwsServiceFromUrl(formValue.gwEndpointUrl) || null)
            : null,
          awsRegion: isIam
            ? (formValue.gwAwsRegion || extractAwsRegionFromUrl(formValue.gwEndpointUrl) || null)
            : null,
          // Only meaningful for an IAM target on a Lambda Function URL — lets the
          // backend grant the gateway role invoke on exactly this function.
          lambdaFunctionName:
            isIam && detectAwsServiceFromUrl(formValue.gwEndpointUrl) === 'lambda'
              ? (formValue.gwLambdaFunctionName?.trim() || null)
              : null,
          oauthScopes:
            isOauth && formValue.gwOauthScopes
              ? formValue.gwOauthScopes.split(/[\s,]+/).map((s: string) => s.trim()).filter((s: string) => s)
              : [],
          grantType: GATEWAY_SUPPORTED_OAUTH_GRANT_TYPE,
          customParameters: null,
          tools: gwTools,
        };
      }

      // Get OAuth provider value (empty string becomes null)
      const requiresOauthProvider = formValue.requiresOauthProvider || null;

      if (this.isEditMode()) {
        // Update existing tool
        await this.adminToolService.updateTool(this.toolId()!, {
          displayName: formValue.displayName,
          description: formValue.description,
          category: formValue.category,
          protocol: formValue.protocol,
          status: formValue.status,
          // Always sent, including as '' — the backend normalises blank to null,
          // which is how an admin clears a note after re-activating a tool.
          // Omitting them instead would make the values unclearable, because
          // the update route dumps with `exclude_unset=True`.
          retirementNote: formValue.retirementNote ?? '',
          retiresOn: formValue.retiresOn ?? '',
          isPublic: formValue.isPublic,
          voiceAvailable: formValue.voiceAvailable === true,
          ...toolEnablementFlags(formValue.toolEnablement),
          requiresOauthProvider: requiresOauthProvider,
          forwardAuthToken: formValue.forwardAuthToken || false,
          tokenExchangeAudience: formValue.tokenExchangeAudience || null,
          mcpConfig: mcpConfig,
          a2aConfig: a2aConfig,
          mcpGatewayConfig: mcpGatewayConfig,
        });
      } else {
        // Create new tool
        await this.adminToolService.createTool({
          toolId: formValue.toolId,
          displayName: formValue.displayName,
          description: formValue.description,
          category: formValue.category,
          protocol: formValue.protocol,
          status: formValue.status,
          // Always sent, including as '' — the backend normalises blank to null,
          // which is how an admin clears a note after re-activating a tool.
          // Omitting them instead would make the values unclearable, because
          // the update route dumps with `exclude_unset=True`.
          retirementNote: formValue.retirementNote ?? '',
          retiresOn: formValue.retiresOn ?? '',
          isPublic: formValue.isPublic,
          voiceAvailable: formValue.voiceAvailable === true,
          ...toolEnablementFlags(formValue.toolEnablement),
          requiresOauthProvider: requiresOauthProvider,
          forwardAuthToken: formValue.forwardAuthToken || false,
          tokenExchangeAudience: formValue.tokenExchangeAudience || null,
          mcpConfig: mcpConfig,
          a2aConfig: a2aConfig,
          mcpGatewayConfig: mcpGatewayConfig,
        });
      }

      await this.router.navigate(['/admin/tools']);
    } catch (err: unknown) {
      console.error('Error saving tool:', err);
      this.error.set(this.describeSaveError(err));
    } finally {
      this.saving.set(false);
    }
  }

  /**
   * Build a friendly error message, distinguishing a Gateway target failure
   * (502, the live AWS target couldn't be created/updated/deleted) from a
   * validation error (400) and a conflict / state divergence (409). The
   * service re-throws the HttpErrorResponse, whose `error.detail` carries the
   * backend message.
   */
  private describeSaveError(err: unknown): string {
    if (err instanceof HttpErrorResponse) {
      const detail =
        (err.error && typeof err.error === 'object' && 'detail' in err.error
          ? String((err.error as { detail: unknown }).detail)
          : '') || err.message;
      switch (err.status) {
        case 400:
          return `Validation error: ${detail}`;
        case 409:
          return `Conflict: ${detail}`;
        case 502:
          return `Gateway target operation failed (the catalog entry was not saved): ${detail}`;
        default:
          return detail || 'Failed to save tool.';
      }
    }
    return err instanceof Error ? err.message : 'Failed to save tool.';
  }
}
