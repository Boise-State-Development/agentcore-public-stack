import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import { Construct } from 'constructs';

import { AppConfig, getResourceName, getRemovalPolicy } from '../../config';
import { publishResourceName } from './resource-names';

export interface AdminTablesConstructProps {
  config: AppConfig;
}

/**
 * AdminTablesConstruct — DynamoDB tables backing user-facing settings
 * and admin-managed surfaces.
 *
 *   - UserSettingsTable    — per-user UI settings and preferences
 *   - UserMenuLinksTable   — admin-managed links rendered in the SPA
 *                            user menu (fixed PK `USER_MENU_LINKS`,
 *                            SK `LINK#<uuid>`)
 *   - AnnouncementsTable   — admin-authored feature announcements
 *                            (fixed PK `ANNOUNCEMENTS`, SK
 *                            `ANNOUNCEMENT#<uuid>`) *and* the per-user
 *                            acknowledgement rows (PK `USER#<id>`, SK
 *                            `ACK#<announcementId>#R<revision>`). The acks
 *                            are why this table — alone among its siblings —
 *                            has a TTL attribute.
 *   - SystemPromptsTable   — admin-managed catalog of custom system
 *                            prompts ("Conversation Modes"). PK
 *                            `PROMPT#<uuid>`, SK `METADATA`. Users
 *                            opt in per-conversation via
 *                            SessionPreferences.selectedPromptId.
 */
export class AdminTablesConstruct extends Construct {
  public readonly userSettingsTable: dynamodb.Table;
  public readonly userMenuLinksTable: dynamodb.Table;
  public readonly announcementsTable: dynamodb.Table;
  public readonly systemPromptsTable: dynamodb.Table;
  public readonly agentTemplatesTable: dynamodb.Table;

  constructor(
    scope: Construct,
    id: string,
    props: AdminTablesConstructProps,
  ) {
    super(scope, id);

    const { config } = props;

    this.userSettingsTable = new dynamodb.Table(this, 'UserSettingsTable', {
      tableName: getResourceName(config, 'user-settings'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: getRemovalPolicy(config),
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
    });



    this.userMenuLinksTable = new dynamodb.Table(this, 'UserMenuLinksTable', {
      tableName: getResourceName(config, 'user-menu-links'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: getRemovalPolicy(config),
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
    });

    this.announcementsTable = new dynamodb.Table(this, 'AnnouncementsTable', {
      tableName: getResourceName(config, 'announcements'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: getRemovalPolicy(config),
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      // Acknowledgement rows carry a `ttl` so the per-user partition stays
      // bounded forever without a sweeper. Announcement rows never set it,
      // and a compliance-bearing ack deliberately clears it.
      timeToLiveAttribute: 'ttl',
    });

    this.systemPromptsTable = new dynamodb.Table(this, 'SystemPromptsTable', {
      tableName: getResourceName(config, 'system-prompts'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: getRemovalPolicy(config),
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
    });

    // Agent templates: admin-managed catalog of curated starting points for new
    // agents. PK `TEMPLATE#<template_id>`, SK `METADATA`. Read by the public
    // `/templates` endpoint (create-agent picker) and admin CRUD. No GSI — the
    // catalog is small, so listing is a Scan (mirrors SystemPromptsTable).
    this.agentTemplatesTable = new dynamodb.Table(this, 'AgentTemplatesTable', {
      tableName: getResourceName(config, 'agent-templates'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: getRemovalPolicy(config),
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
    });

    // ── SSM publications (consumed by restore tooling, app-api runtime) ──
    publishResourceName(this, 'UserSettingsTableNameParameter', config, {
      manifest: 'data',
      key: 'settings/user-settings-table-name',
      value: this.userSettingsTable.tableName,
      description: 'User settings table name',
    });

    publishResourceName(this, 'UserMenuLinksTableNameParameter', config, {
      manifest: 'data',
      key: 'admin/user-menu-links-table-name',
      value: this.userMenuLinksTable.tableName,
      description: 'User menu links table name',
    });

    publishResourceName(this, 'AnnouncementsTableNameParameter', config, {
      manifest: 'data',
      key: 'admin/announcements-table-name',
      value: this.announcementsTable.tableName,
      description: 'Announcements table name',
    });

    // System prompts and agent templates publish the table name only.
    // Runtime services use typed construct refs through
    // PlatformComputeRefs; an ARN is derivable from the name, and the
    // ARN parameters these two once had were read by nothing while each
    // spent one of the stack's 500 resources.
    publishResourceName(this, 'SystemPromptsTableNameParameter', config, {
      manifest: 'data',
      key: 'admin/system-prompts-table-name',
      value: this.systemPromptsTable.tableName,
      description: 'System prompts DynamoDB table name',
    });

    publishResourceName(this, 'AgentTemplatesTableNameParameter', config, {
      manifest: 'data',
      key: 'admin/agent-templates-table-name',
      value: this.agentTemplatesTable.tableName,
      description: 'Agent templates DynamoDB table name',
    });
  }
}
