import { describe, it, expect, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { ToolFormPage } from './tool-form.page';
import { AdminToolService } from '../services/admin-tool.service';
import { ConnectorsService } from '../../connectors/services/connectors.service';
import {
  detectAwsServiceFromUrl,
  extractAwsRegionFromUrl,
  isReservedHeaderName,
} from '../models/admin-tool.model';

/**
 * Phase 5 (#419): the protocol='mcp' Gateway target section of the admin tool
 * form — that onSubmit builds the correct mcpGatewayConfig payload per
 * credential type, and that a 502 (Gateway target failed) is surfaced
 * distinctly from a 400 (validation).
 */
describe('ToolFormPage — Gateway target (protocol=mcp)', () => {
  let adminToolService: {
    createTool: ReturnType<typeof vi.fn>;
    updateTool: ReturnType<typeof vi.fn>;
    fetchTool: ReturnType<typeof vi.fn>;
    discoverMCPTools: ReturnType<typeof vi.fn>;
  };

  function makeComponent(): ToolFormPage {
    adminToolService = {
      createTool: vi.fn().mockResolvedValue({}),
      updateTool: vi.fn().mockResolvedValue({}),
      fetchTool: vi.fn(),
      discoverMCPTools: vi.fn().mockResolvedValue({ tools: [] }),
    };

    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ToolFormPage],
      providers: [
        provideRouter([]),
        { provide: AdminToolService, useValue: adminToolService },
        { provide: ConnectorsService, useValue: { getEnabledConnectors: () => [] } },
      ],
    });
    const cmp = TestBed.createComponent(ToolFormPage).componentInstance;
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    return cmp;
  }

  afterEach(() => TestBed.resetTestingModule());

  function fillBaseGatewayForm(cmp: ToolFormPage): void {
    cmp.form.patchValue({
      toolId: 'gw_weather',
      displayName: 'Weather (Gateway)',
      description: 'Weather via the AgentCore Gateway',
      protocol: 'mcp',
      gwTargetName: 'weather-target',
      gwEndpointUrl: 'https://example.com/mcp',
    });
  }

  it('builds a public (none) gateway config by default', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.addGwTool();
    cmp.gwToolsArray.at(0).patchValue({ name: 'get_forecast', needsApproval: true });

    await cmp.onSubmit();

    expect(adminToolService.createTool).toHaveBeenCalledTimes(1);
    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.credentialType).toBe('none');
    expect(cfg.credentialProviderArn).toBeNull();
    expect(cfg.awsService).toBeNull();
    expect(cfg.tools).toEqual([
      { name: 'get_forecast', needsApproval: true, alwaysOn: false, readOnly: false, writes: false, description: null },
    ]);
  });

  it('builds an IAM gateway config with aws service', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role', gwAwsService: 'lambda', gwAwsRegion: 'us-west-2' });

    await cmp.onSubmit();

    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.credentialType).toBe('gateway_iam_role');
    expect(cfg.awsService).toBe('lambda');
    expect(cfg.awsRegion).toBe('us-west-2');
    expect(cfg.credentialProviderArn).toBeNull();
  });

  it('builds an OAuth gateway config (ARN + parsed scopes) and forces DEFAULT listing', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    // Set DYNAMIC first, then switch to OAuth — co-gating must force DEFAULT.
    cmp.form.patchValue({ gwListingMode: 'dynamic' });
    cmp.form.patchValue({
      gwCredentialType: 'oauth',
      gwCredentialProviderArn: 'arn:aws:bedrock-agentcore:us-west-2:1:token-vault/default/oauth2credentialprovider/gh',
      gwOauthScopes: 'repo read:user',
    });

    await cmp.onSubmit();

    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.credentialType).toBe('oauth');
    expect(cfg.listingMode).toBe('default');
    expect(cfg.credentialProviderArn).toContain('oauth2credentialprovider/gh');
    expect(cfg.oauthScopes).toEqual(['repo', 'read:user']);
    // Client Credentials is the only grant a Gateway target can be saved with (#454).
    expect(cfg.grantType).toBe('client_credentials');
  });

  function gatewayToolRow(grantType: string, credentialType = 'oauth') {
    return {
      toolId: 'gw_old',
      displayName: 'Old OAuth target',
      description: 'Saved before #454',
      category: 'utility',
      protocol: 'mcp',
      status: 'active',
      isPublic: false,
      mcpGatewayConfig: {
        targetName: 'old-target',
        endpointUrl: 'https://old.example.com/mcp',
        listingMode: 'default',
        credentialType,
        credentialProviderArn: 'arn:aws:bedrock-agentcore:us-west-2:1:token-vault/default/oauth2credentialprovider/old',
        oauthScopes: ['read'],
        grantType,
        customParameters: null,
        tools: [],
      },
    };
  }

  it('warns that saving switches a pre-#454 3LO target to Client Credentials', async () => {
    const cmp = makeComponent();
    adminToolService.fetchTool.mockResolvedValue(gatewayToolRow('authorization_code'));
    cmp.toolId.set('gw_old');
    await cmp.loadTool('gw_old');

    expect(cmp.legacyGatewayGrantType()).toBe('authorization_code');

    await cmp.onSubmit();
    expect(adminToolService.updateTool).toHaveBeenCalledTimes(1);
    const cfg = adminToolService.updateTool.mock.calls[0][1].mcpGatewayConfig;
    expect(cfg.grantType).toBe('client_credentials');
  });

  it('does not warn for a Client Credentials target or a non-OAuth row', async () => {
    const cmp = makeComponent();
    adminToolService.fetchTool.mockResolvedValue(gatewayToolRow('client_credentials'));
    await cmp.loadTool('gw_old');
    expect(cmp.legacyGatewayGrantType()).toBeNull();

    // Non-OAuth rows saved before #454 stored authorization_code as the default.
    adminToolService.fetchTool.mockResolvedValue(gatewayToolRow('authorization_code', 'gateway_iam_role'));
    await cmp.loadTool('gw_old');
    expect(cmp.legacyGatewayGrantType()).toBeNull();
  });

  it('discovers tools from the gateway endpoint and merges them into the rows', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role', gwAwsService: 'lambda' });
    // Pre-existing manual row whose approval flag must be preserved on merge.
    cmp.addGwTool();
    cmp.gwToolsArray.at(0).patchValue({ name: 'get_forecast', needsApproval: true });

    adminToolService.discoverMCPTools.mockResolvedValueOnce({
      tools: [
        { name: 'get_forecast', description: 'forecast' },
        { name: 'set_alert', description: 'writes' },
      ],
    });

    await cmp.discoverGatewayTools();

    // IAM target → discovery signs with aws-iam against the endpoint URL.
    expect(adminToolService.discoverMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ serverUrl: 'https://example.com/mcp', authType: 'aws-iam' }),
    );
    const names = cmp.gwToolsArray.controls.map((c) => c.get('name')?.value);
    expect(names).toEqual(['get_forecast', 'set_alert']);
    // Existing approval flag preserved; not duplicated.
    expect(cmp.gwToolsArray.at(0).get('needsApproval')?.value).toBe(true);
  });

  it('maps non-IAM credential types to an unauthenticated discovery attempt', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.form.patchValue({
      gwCredentialType: 'oauth',
      gwCredentialProviderArn: 'arn:...:oauth2credentialprovider/x',
    });

    await cmp.discoverGatewayTools();

    expect(adminToolService.discoverMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ authType: 'none' }),
    );
  });

  it('surfaces a 502 (Gateway target failed) distinctly from a 400 (validation)', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);

    adminToolService.createTool.mockRejectedValueOnce(
      new HttpErrorResponse({ status: 502, error: { detail: 'CreateGatewayTarget failed' } }),
    );
    await cmp.onSubmit();
    expect(cmp.error()).toContain('Gateway target operation failed');
    expect(cmp.error()).toContain('CreateGatewayTarget failed');

    adminToolService.createTool.mockRejectedValueOnce(
      new HttpErrorResponse({ status: 400, error: { detail: 'mcp_gateway_config required' } }),
    );
    await cmp.onSubmit();
    expect(cmp.error()).toContain('Validation error');
  });

  it('auto-derives aws service + region from a Lambda URL when IAM is selected', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    // Pick IAM, then enter an AWS-hosted endpoint — fields should self-populate.
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role' });
    cmp.form.patchValue({
      gwEndpointUrl: 'https://abc123.lambda-url.us-east-1.on.aws/mcp',
    });

    expect(cmp.form.get('gwAwsService')?.value).toBe('lambda');
    expect(cmp.form.get('gwAwsRegion')?.value).toBe('us-east-1');

    await cmp.onSubmit();
    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.awsService).toBe('lambda');
    expect(cfg.awsRegion).toBe('us-east-1');
  });

  it('does not clobber a hand-edited aws service when the URL changes', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role' });
    cmp.form.patchValue({ gwEndpointUrl: 'https://abc.lambda-url.us-west-2.on.aws/mcp' });
    expect(cmp.form.get('gwAwsService')?.value).toBe('lambda');

    // Admin overrides the service, then edits the URL — override must survive.
    cmp.form.get('gwAwsService')?.setValue('my-private-service');
    cmp.form.patchValue({ gwEndpointUrl: 'https://def.execute-api.eu-west-1.amazonaws.com/mcp' });

    expect(cmp.form.get('gwAwsService')?.value).toBe('my-private-service');
    // Region wasn't overridden, so it still tracks the URL.
    expect(cmp.form.get('gwAwsRegion')?.value).toBe('eu-west-1');
  });

  it('falls back to deriving aws service at save when the field is blank', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    // Simulate legacy/edit state: IAM with a known URL but a blank service.
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role' });
    cmp.form.patchValue({ gwEndpointUrl: 'https://gw.bedrock-agentcore.us-west-2.amazonaws.com/mcp' });
    cmp.form.get('gwAwsService')?.setValue('', { emitEvent: false });
    cmp.form.get('gwAwsRegion')?.setValue('', { emitEvent: false });

    await cmp.onSubmit();
    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.awsService).toBe('bedrock-agentcore');
    expect(cfg.awsRegion).toBe('us-west-2');
  });

  it('leaves the aws service blank for an unrecognised (custom-domain) host', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);
    cmp.form.patchValue({ gwCredentialType: 'gateway_iam_role' });
    cmp.form.patchValue({ gwEndpointUrl: 'https://mcp.mycorp.example.com/mcp' });

    expect(cmp.form.get('gwAwsService')?.value).toBe('');
    expect(cmp.form.get('gwAwsRegion')?.value).toBe('');
  });

  it('sends lambdaFunctionName for an IAM Lambda-URL target, null otherwise', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);

    // IAM + Lambda URL → the function name is sent so the backend can grant invoke.
    cmp.form.patchValue({
      gwCredentialType: 'gateway_iam_role',
      gwEndpointUrl: 'https://abc.lambda-url.us-west-2.on.aws/mcp',
      gwLambdaFunctionName: 'mcp-class-search-dev',
    });
    expect(cmp.isLambdaUrlEndpoint()).toBe(true);
    await cmp.onSubmit();
    let cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.lambdaFunctionName).toBe('mcp-class-search-dev');

    // Non-Lambda endpoint → not applicable, sent as null even if a stale value lingers.
    adminToolService.createTool.mockClear();
    cmp.form.patchValue({ gwEndpointUrl: 'https://mcp.example.com/mcp' });
    expect(cmp.isLambdaUrlEndpoint()).toBe(false);
    await cmp.onSubmit();
    cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.lambdaFunctionName).toBeNull();
  });

  it('recommends IAM only when an AWS-hosted endpoint is left on None', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillBaseGatewayForm(cmp);

    // None + AWS host → recommend IAM.
    cmp.form.patchValue({
      gwCredentialType: 'none',
      gwEndpointUrl: 'https://abc.lambda-url.us-west-2.on.aws/mcp',
    });
    expect(cmp.showIamRecommendation()).toBe(true);

    // None + custom domain → no recommendation (we can't tell it needs IAM).
    cmp.form.patchValue({ gwEndpointUrl: 'https://mcp.example.com/mcp' });
    expect(cmp.showIamRecommendation()).toBe(false);

    // Already on IAM → nothing to recommend.
    cmp.form.patchValue({
      gwCredentialType: 'gateway_iam_role',
      gwEndpointUrl: 'https://abc.lambda-url.us-west-2.on.aws/mcp',
    });
    expect(cmp.showIamRecommendation()).toBe(false);
  });
});

describe('ToolFormPage — external MCP OAuth discovery (protocol=mcp_external)', () => {
  let adminToolService: {
    createTool: ReturnType<typeof vi.fn>;
    updateTool: ReturnType<typeof vi.fn>;
    fetchTool: ReturnType<typeof vi.fn>;
    discoverMCPTools: ReturnType<typeof vi.fn>;
  };

  function makeComponent(): ToolFormPage {
    adminToolService = {
      createTool: vi.fn().mockResolvedValue({}),
      updateTool: vi.fn().mockResolvedValue({}),
      fetchTool: vi.fn(),
      discoverMCPTools: vi.fn().mockResolvedValue({ tools: [] }),
    };

    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ToolFormPage],
      providers: [
        provideRouter([]),
        { provide: AdminToolService, useValue: adminToolService },
        {
          provide: ConnectorsService,
          useValue: {
            getEnabledConnectors: () => [{ providerId: 'github', displayName: 'GitHub' }],
          },
        },
      ],
    });
    const cmp = TestBed.createComponent(ToolFormPage).componentInstance;
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    return cmp;
  }

  afterEach(() => TestBed.resetTestingModule());

  it('sends the selected OAuth provider so the server is discovered with the admin token', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    cmp.form.patchValue({
      toolId: 'github_mcp',
      displayName: 'GitHub',
      description: 'GitHub remote MCP server',
      protocol: 'mcp_external',
      mcpServerUrl: 'https://api.githubcopilot.com/mcp/',
      mcpTransport: 'streamable-http',
      mcpAuthType: 'oauth2',
      requiresOauthProvider: 'github',
    });

    await cmp.discoverMcpTools();

    expect(adminToolService.discoverMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({
        serverUrl: 'https://api.githubcopilot.com/mcp/',
        authType: 'oauth2',
        requiresOauthProvider: 'github',
      }),
    );
  });

  it('removes the clicked (middle) MCP tool row, not the last one, in the rendered list', async () => {
    makeComponent();
    const fixture = TestBed.createComponent(ToolFormPage);
    const cmp = fixture.componentInstance;
    await cmp.ngOnInit();
    cmp.form.patchValue({
      toolId: 'x_mcp',
      displayName: 'X',
      description: 'A public MCP server',
      protocol: 'mcp_external',
      mcpServerUrl: 'https://mcp.example.com/mcp',
      mcpAuthType: 'none',
    });

    // Populate rows the same way discovery does (merged into the FormArray).
    adminToolService.discoverMCPTools.mockResolvedValueOnce({
      tools: [{ name: 'alpha_tool' }, { name: 'beta_tool' }, { name: 'gamma_tool' }],
    });
    await cmp.discoverMcpTools();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const el: HTMLElement = fixture.nativeElement;
    const renderedNames = (): string[] =>
      Array.from(el.querySelectorAll<HTMLInputElement>('input[aria-label^="Tool name "]')).map(
        (i) => i.value,
      );
    expect(renderedNames()).toEqual(['alpha_tool', 'beta_tool', 'gamma_tool']);

    const removeMiddle = el.querySelector<HTMLButtonElement>('button[aria-label="Remove tool 2"]');
    expect(removeMiddle).not.toBeNull();
    removeMiddle!.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(cmp.mcpToolsArray.controls.map((c) => c.get('name')?.value)).toEqual([
      'alpha_tool',
      'gamma_tool',
    ]);
    expect(renderedNames()).toEqual(['alpha_tool', 'gamma_tool']);

    // Rendered inputs must stay bound to the surviving controls: editing the
    // second input updates gamma's FormGroup, not a detached/stale one.
    const inputs = el.querySelectorAll<HTMLInputElement>('input[aria-label^="Tool name "]');
    inputs[1].value = 'gamma_edited';
    inputs[1].dispatchEvent(new Event('input'));
    expect(cmp.mcpToolsArray.at(1).get('name')?.value).toBe('gamma_edited');
  });

  it('sends a null provider when none is selected', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    cmp.form.patchValue({
      toolId: 'x_mcp',
      displayName: 'X',
      description: 'A public MCP server',
      protocol: 'mcp_external',
      mcpServerUrl: 'https://mcp.example.com/mcp',
      mcpAuthType: 'none',
    });

    await cmp.discoverMcpTools();

    expect(adminToolService.discoverMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ requiresOauthProvider: null }),
    );
  });
});

describe('ToolFormPage — external MCP custom headers (protocol=mcp_external)', () => {
  let adminToolService: {
    createTool: ReturnType<typeof vi.fn>;
    updateTool: ReturnType<typeof vi.fn>;
    fetchTool: ReturnType<typeof vi.fn>;
    discoverMCPTools: ReturnType<typeof vi.fn>;
  };

  function makeComponent(): ToolFormPage {
    adminToolService = {
      createTool: vi.fn().mockResolvedValue({}),
      updateTool: vi.fn().mockResolvedValue({}),
      fetchTool: vi.fn(),
      discoverMCPTools: vi.fn().mockResolvedValue({ tools: [] }),
    };

    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ToolFormPage],
      providers: [
        provideRouter([]),
        { provide: AdminToolService, useValue: adminToolService },
        { provide: ConnectorsService, useValue: { getEnabledConnectors: () => [] } },
      ],
    });
    const cmp = TestBed.createComponent(ToolFormPage).componentInstance;
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    return cmp;
  }

  afterEach(() => TestBed.resetTestingModule());

  function fillGithubForm(cmp: ToolFormPage): void {
    cmp.form.patchValue({
      toolId: 'github_issues',
      displayName: 'GitHub Issues',
      description: 'GitHub remote MCP server',
      protocol: 'mcp_external',
      mcpServerUrl: 'https://api.githubcopilot.com/mcp/',
      mcpAuthType: 'none',
    });
  }

  it('sends the header rows as customHeaders on save, trimmed', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillGithubForm(cmp);
    cmp.addMcpHeader();
    cmp.mcpHeadersArray.at(0).patchValue({ name: 'X-MCP-Toolsets', value: ' issues,context ' });

    await cmp.onSubmit();

    const cfg = adminToolService.createTool.mock.calls[0][0].mcpConfig;
    expect(cfg.customHeaders).toEqual({ 'X-MCP-Toolsets': 'issues,context' });
  });

  it('sends an empty map when every row is removed, so an update clears them', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillGithubForm(cmp);

    await cmp.onSubmit();

    expect(adminToolService.createTool.mock.calls[0][0].mcpConfig.customHeaders).toEqual({});
  });

  it('discovers with the same headers the agent will send', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillGithubForm(cmp);
    cmp.addMcpHeader();
    cmp.mcpHeadersArray.at(0).patchValue({ name: 'X-MCP-Toolsets', value: 'issues,context' });

    await cmp.discoverMcpTools();

    expect(adminToolService.discoverMCPTools).toHaveBeenCalledWith(
      expect.objectContaining({ customHeaders: { 'X-MCP-Toolsets': 'issues,context' } }),
    );
  });

  it('loads saved headers into rows when editing', async () => {
    const cmp = makeComponent();
    adminToolService.fetchTool.mockResolvedValue({
      toolId: 'github_issues',
      displayName: 'GitHub Issues',
      description: 'GitHub remote MCP server',
      category: 'utility',
      protocol: 'mcp_external',
      status: 'active',
      isPublic: false,
      enabledByDefault: false,
      mcpConfig: {
        serverUrl: 'https://api.githubcopilot.com/mcp/',
        transport: 'streamable-http',
        authType: 'none',
        customHeaders: { 'X-MCP-Toolsets': 'issues,context' },
        tools: [],
        healthCheckEnabled: false,
        healthCheckIntervalSeconds: 300,
      },
    });

    await cmp.loadTool('github_issues');

    expect(cmp.mcpHeadersArray.getRawValue()).toEqual([
      { name: 'X-MCP-Toolsets', value: 'issues,context' },
    ]);
  });

  it('marks a reserved or malformed header name invalid, blocking save', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    fillGithubForm(cmp);
    cmp.addMcpHeader();
    const row = cmp.mcpHeadersArray.at(0);

    row.patchValue({ name: 'Authorization', value: 'Bearer x' });
    expect(row.get('name')?.hasError('reservedHeader')).toBe(true);
    expect(cmp.reservedHeaderName('Authorization')).toBe('Authorization');

    row.patchValue({ name: 'X Bad', value: 'v' });
    expect(row.get('name')?.hasError('pattern')).toBe(true);

    await cmp.onSubmit();
    expect(adminToolService.createTool).not.toHaveBeenCalled();
  });

  it('renders a row per header and warns on a reserved name', async () => {
    makeComponent();
    const fixture = TestBed.createComponent(ToolFormPage);
    const cmp = fixture.componentInstance;
    await cmp.ngOnInit();
    fillGithubForm(cmp);
    cmp.addMcpHeader();
    cmp.addMcpHeader();
    cmp.mcpHeadersArray.at(0).patchValue({ name: 'X-MCP-Toolsets', value: 'issues,context' });
    cmp.mcpHeadersArray.at(1).patchValue({ name: 'Cookie', value: 'a=b' });
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const el: HTMLElement = fixture.nativeElement;
    const names = Array.from(
      el.querySelectorAll<HTMLInputElement>('input[aria-label^="Header name "]'),
    ).map((i) => i.value);
    expect(names).toEqual(['X-MCP-Toolsets', 'Cookie']);
    expect(el.textContent).toContain("Cookie is set by the connection's transport");

    el.querySelector<HTMLButtonElement>('button[aria-label="Remove header 2"]')!.click();
    fixture.detectChanges();
    expect(cmp.mcpHeadersArray.length).toBe(1);
  });

  it('caps the editor at the backend limit', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    expect(cmp.maxCustomHeaders).toBe(10);
  });
});

describe('isReservedHeaderName', () => {
  it('matches transport/auth-owned names case-insensitively, and the SigV4 prefix', () => {
    expect(isReservedHeaderName('authorization')).toBe(true);
    expect(isReservedHeaderName('Mcp-Session-Id')).toBe(true);
    expect(isReservedHeaderName('X-Amz-Security-Token')).toBe(true);
    expect(isReservedHeaderName('X-MCP-Toolsets')).toBe(false);
  });
});

describe('AWS endpoint derivation helpers', () => {
  it('detects the AWS service from known endpoint hosts', () => {
    expect(detectAwsServiceFromUrl('https://x.lambda-url.us-west-2.on.aws/mcp')).toBe('lambda');
    expect(detectAwsServiceFromUrl('https://x.execute-api.us-east-1.amazonaws.com/p')).toBe('execute-api');
    expect(detectAwsServiceFromUrl('https://g.bedrock-agentcore.eu-west-1.amazonaws.com/')).toBe(
      'bedrock-agentcore',
    );
  });

  it('returns empty string for an unrecognised host (no lambda default)', () => {
    expect(detectAwsServiceFromUrl('https://mcp.example.com/mcp')).toBe('');
    expect(detectAwsServiceFromUrl('')).toBe('');
  });

  it('extracts the region from known endpoint hosts', () => {
    expect(extractAwsRegionFromUrl('https://x.lambda-url.ap-south-1.on.aws/mcp')).toBe('ap-south-1');
    expect(extractAwsRegionFromUrl('https://x.execute-api.us-east-2.amazonaws.com/p')).toBe('us-east-2');
    expect(extractAwsRegionFromUrl('https://mcp.example.com/mcp')).toBe('');
  });
});

/**
 * AgentCore Web Search: a built-in connector registered through the same
 * protocol='mcp' section — no endpoint, the catalog fields preset, and the
 * target type fixed once the target exists.
 */
describe('ToolFormPage — AgentCore Web Search connector', () => {
  let adminToolService: {
    createTool: ReturnType<typeof vi.fn>;
    updateTool: ReturnType<typeof vi.fn>;
    fetchTool: ReturnType<typeof vi.fn>;
  };

  function makeComponent(): ToolFormPage {
    adminToolService = {
      createTool: vi.fn().mockResolvedValue({}),
      updateTool: vi.fn().mockResolvedValue({}),
      fetchTool: vi.fn(),
    };
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ToolFormPage],
      providers: [
        provideRouter([]),
        { provide: AdminToolService, useValue: adminToolService },
        { provide: ConnectorsService, useValue: { getEnabledConnectors: () => [] } },
      ],
    });
    const cmp = TestBed.createComponent(ToolFormPage).componentInstance;
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    return cmp;
  }

  afterEach(() => TestBed.resetTestingModule());

  it('presets the empty catalog fields without overwriting typed ones', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    cmp.form.patchValue({ protocol: 'mcp', displayName: 'Campus Web Search' });

    cmp.form.patchValue({ gwTargetKind: 'web-search' });

    expect(cmp.gatewayTargetKind()).toBe('web-search');
    expect(cmp.form.get('toolId')?.value).toBe('agentcore_web_search');
    expect(cmp.form.get('gwTargetName')?.value).toBe('web-search');
    expect(cmp.form.get('category')?.value).toBe('search');
    expect(cmp.form.get('displayName')?.value).toBe('Campus Web Search');
  });

  it('submits a connector config with parsed domain lists and no endpoint', async () => {
    const cmp = makeComponent();
    await cmp.ngOnInit();
    cmp.form.patchValue({ protocol: 'mcp', gwTargetKind: 'web-search' });
    cmp.form.patchValue({
      gwEndpointUrl: 'https://left-over.example.com/mcp',
      gwDomainInclude: 'boisestate.edu\nnih.gov, nsf.gov',
      gwDomainExclude: '',
    });

    await cmp.onSubmit();

    expect(adminToolService.createTool).toHaveBeenCalledTimes(1);
    const cfg = adminToolService.createTool.mock.calls[0][0].mcpGatewayConfig;
    expect(cfg.connectorId).toBe('web-search');
    expect(cfg.endpointUrl).toBe('');
    expect(cfg.connectorVersion).toBeNull();
    expect(cfg.domainInclude).toEqual(['boisestate.edu', 'nih.gov', 'nsf.gov']);
    expect(cfg.domainExclude).toEqual([]);
    expect(cfg.tools).toEqual([]);
  });

  it('loads an existing connector tool with the target type locked', async () => {
    const cmp = makeComponent();
    adminToolService.fetchTool.mockResolvedValue({
      toolId: 'agentcore_web_search',
      displayName: 'Web Search',
      description: 'Search the web',
      category: 'search',
      protocol: 'mcp',
      status: 'active',
      isPublic: false,
      enabledByDefault: false,
      mcpGatewayConfig: {
        targetName: 'web-search',
        endpointUrl: '',
        connectorId: 'web-search',
        connectorVersion: '1.3.0',
        domainInclude: [],
        domainExclude: ['example.com'],
        listingMode: 'default',
        credentialType: 'gateway_iam_role',
        oauthScopes: [],
        grantType: 'authorization_code',
        tools: [{ name: 'WebSearch', needsApproval: false, alwaysOn: true }],
        targetId: 'TGT1',
      },
    });
    TestBed.inject(Router);
    await (cmp as unknown as { loadTool(id: string): Promise<void> }).loadTool('agentcore_web_search');

    expect(cmp.gatewayTargetKind()).toBe('web-search');
    expect(cmp.form.get('gwTargetKind')?.disabled).toBe(true);
    expect(cmp.form.get('gwDomainExclude')?.value).toBe('example.com');
  });
});
