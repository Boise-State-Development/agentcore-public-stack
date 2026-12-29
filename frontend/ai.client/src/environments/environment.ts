// Local-dev environment (`ng serve`, `ng test`). Deployed builds replace this with
// environment.development.ts (dev) or environment.production.ts (prod) via
// angular.json fileReplacements.
import { FeatureFlags } from './feature-flags';

export const environment = {
    appApiUrl: 'http://localhost:8000',
    // Proactive new-build check (AppUpdateService). Inert on the dev server,
    // whose unhashed `main.js` gives it nothing to compare.
    versionCheckEnabled: true,
    // Front-end feature switches (feature-flags.ts). Finished features are on, and
    // in-development ones off until you choose to turn them on; match your
    // backend's *_ENABLED values.
    features: {
        projects: true,
        conversationSearch: true,
        userGrants: true,
        sessionPrewarm: false,
        // The backend builds the turn's agent while the user types (SESSION_PREWARM_PREPARE_ENABLED).
        sessionPrewarmPrepare: false,
        clientTurnTiming: true,
        largeDocumentAttachments: true,
        folderAttachments: true,
        attachmentKb: false,
        folderSync: true,
        sourceProvenance: true,
        attachmentPlan: false,
        documentExtract: true,
        fieldSetAuthoring: true,
        skillBundleImport: false,
        skillVersionHistory: false,
        handoffs: false,
        handoffBrief: false,
        workflowRuns: false,
        workflows: false,
        promptSteps: false,
        checklistSteps: false,
        agentVersionPinning: false,
        sessionRewind: true,
        sessionFork: true,
        quotaRequests: false,
        projectFileReadiness: false,
        awsLimits: false,
        personalAssistants: false,
        organizeLists: false,
        knowledgeBaseMode: false,
        releaseLedger: false,
        attachmentCards: false,
        mcpElicitation: false,
        proactiveRuns: false,
        standingThreads: false,
        pushNotifications: false,
        apiKeyGateway: false,
        compactionSettings: false,
    } satisfies FeatureFlags,
};
