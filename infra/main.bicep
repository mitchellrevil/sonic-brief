targetScope = 'resourceGroup'

param environment string = 'dev'
param appName string = 'cbrief'
param location string = 'uksouth'
param staticWebAppLocation string = 'westeurope'
param corsOrigins string = ''
param storageCorsAllowedMethods array = [
  'PUT'
  'DELETE'
]
param appServicePlanSkuName string = 'B2'
@minValue(1)
param appServicePlanCapacity int = 1
param aiRegion string = 'swedencentral'
@description('Speech region supporting MAI-Transcribe-2. Application resources use location independently.')
param speechRegion string = 'northeurope'
param functionAppEnabled bool = true
@description('Select MAI-Transcribe-2 enhanced mode for eligible fast transcription requests.')
param enableMaiTranscribe2 bool = true
param migrationPrincipalId string = ''
param manageRoleAssignments bool = false
param adoptionEnabled bool = true
param diagnosticsEnabled bool = true
@description('Existing action groups to retain for Application Insights failure alerts.')
param failureAnomalyActionGroupIds array = []
param enableFailureAnomalyAlert bool = false
param activityAggregationEnabled bool = true
param releaseId string = 'unversioned'
param aiAccountResourceName string = 'ais-${appName}-${aiRegion}-${environment}'
param speechAccountResourceName string = 'speech-${appName}-${speechRegion}-${environment}'
param aiProjectResourceName string = 'proj-${appName}-${aiRegion}-${environment}'
param webAppResourceName string = 'app-${appName}-${location}-${environment}'
param functionAppResourceName string = 'func-${appName}-${location}-${environment}'
param staticWebAppCustomDomains array = []

@description('Additional model deployments enabled by an environment parameter file.')
param additionalAiDeployments array = []

@minLength(1)
param entraApiScope string

@secure()
@minLength(1)
param jwtSecretKey string

@minLength(1)
param microsoftClientId string

@minLength(1)
param microsoftTenantId string


var resourceGroupName = resourceGroup().name
var tags = {
  app: appName
  environment: environment
}

var recordingsContainerName = 'recordingscontainer'
var transcriptsContainerName = 'transcripts'
var functionPackagesContainerName = 'functionpackages'
var reprocessQueueName = 'analysis-reprocess'
var cosmosDatabaseName = 'Voice-transcription'
var cosmosDbPrefix = 'voice_'
var aiDeploymentName = 'gpt-5.4'
var agentChatModel = 'gpt-5.6-luna'
var speakerIdentificationModel = 'gpt-5.6-luna'
var azureOpenAiApiVersion = '2024-12-01-preview'
var jwtAlgorithm = 'HS256'
var jwtAccessTokenExpireMinutes = '3000'
var maxUploadSizeMb = '2048'
var enableFastTranscription = 'true'
var fastTranscriptionThresholdMinutes = '120'
var enableReasoning = 'false'
var reasoningLevel = 'medium'
var webAppCommandLine = 'PYTHONPATH=/home/site/wwwroot/.python_packages/lib/site-packages python3 -m gunicorn -w 2 -k uvicorn.workers.UvicornWorker app.main:app --bind 0.0.0.0:8000 --log-level info --error-logfile -'

var storageAccountName = 'st${appName}${location}${environment}'
var appServicePlanName = 'asp-${appName}-${location}-${environment}'
var functionAppName = functionAppResourceName
var webAppName = webAppResourceName
var cosmosDbName = 'cosmos-${appName}-${location}-${environment}'
var logAnalyticsName = 'log-${appName}-${location}-${environment}'
var appInsightsName = 'appi-${appName}-${location}-${environment}'
var staticWebAppName = 'stapp-${appName}-${staticWebAppLocation}-${environment}'
var aiAccountName = aiAccountResourceName
var speechAccountName = speechAccountResourceName
var aiProjectName = aiProjectResourceName
var keyVaultName = 'kv-${appName}-${location}-${environment}'
var recordingsContainerUrl = '${storage.outputs.primaryEndpoints.blob}${recordingsContainerName}/'
var aiEndpointValue = aiAccount.outputs.endpoint
var speechEndpointValue = speech.outputs.endpoint
var keyVaultSecretUris = keyVault.outputs.secretUris

var aiDeployments = concat([
  {
    name: 'gpt-5.6-luna'
    modelName: 'gpt-5.6-luna'
    modelVersion: '2026-07-09'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-5.6-sol'
    modelName: 'gpt-5.6-sol'
    modelVersion: '2026-07-09'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'GPT-5.5'
    modelName: 'gpt-5.5'
    modelVersion: '2026-04-24'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-5.4'
    modelName: 'gpt-5.4'
    modelVersion: '2026-03-05'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-5.1'
    modelName: 'gpt-5.1'
    modelVersion: '2025-11-13'
    skuName: 'GlobalStandard'
    capacity: 769
  }
  {
    name: 'gpt-5-nano'
    modelName: 'gpt-5-nano'
    modelVersion: '2025-08-07'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-5-mini'
    modelName: 'gpt-5-mini'
    modelVersion: '2025-08-07'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-4.1'
    modelName: 'gpt-4.1'
    modelVersion: '2025-04-14'
    skuName: 'GlobalStandard'
    capacity: 50
  }
  {
    name: 'gpt-4o'
    modelName: 'gpt-4o'
    modelVersion: '2024-08-06'
    skuName: 'GlobalStandard'
    capacity: 250
  }
  {
    name: 'gpt-4o-mini'
    // Preserve the deployment alias referenced by migrated prompt settings.
    // GPT-4o mini no longer accepts new deployments; use its chat-compatible successor.
    modelName: 'gpt-4.1-mini'
    modelVersion: '2025-04-14'
    skuName: 'GlobalStandard'
    capacity: 250
  }
], additionalAiDeployments)

module keyVault 'modules/key_vault.bicep' = {
  name: 'keyVault'
  params: {
    name: keyVaultName
    location: location
    tags: tags
    jwtSecretKey: jwtSecretKey
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    name: storageAccountName
    location: location
    tags: tags
    corsOrigins: corsOrigins
    corsAllowedMethods: storageCorsAllowedMethods
    containerNames: [
      recordingsContainerName
      transcriptsContainerName
      functionPackagesContainerName
    ]
    queueNames: [
      reprocessQueueName
      'recording-processing'
    ]
  }
}

module cosmosDb 'modules/cosmos_db.bicep' = {
  name: 'cosmosDb'
  params: {
    name: cosmosDbName
    location: location
    tags: tags
    capacityMode: 'Serverless'
    totalThroughputLimit: 4000
    databases: [
      {
        name: cosmosDatabaseName
        containers: [
          {
            name: 'voice_auth'
            partitionKey: {
              paths: ['/id']
              kind: 'Hash'
              version: 2
            }
            indexingPolicy: loadJsonContent('indexing_policies/voice_auth_indexing_policy.json')
          }
          {
            name: 'announcements'
            partitionKey: {
              paths: ['/id']
              kind: 'Hash'
              version: 2
            }
            indexingPolicy: loadJsonContent('indexing_policies/announcements_indexing_policy.json')
          }
          {
            name: 'voice_audit_logs'
            partitionKey: {
              paths: ['/user_id']
              kind: 'Hash'
              version: 2
            }
            indexingPolicy: loadJsonContent('indexing_policies/voice_audit_logs_indexing_policy.json')
          }
          {
            name: 'voice_prompts'
            partitionKey: {
              paths: ['/id']
              kind: 'Hash'
              version: 2
            }
            indexingPolicy: loadJsonContent('indexing_policies/voice_prompts_indexing_policy.json')
          }
          {
            name: 'voice_jobs'
            partitionKey: {
              paths: ['/id']
              kind: 'Hash'
              version: 2
            }
            defaultTtl: 2592000
            indexingPolicy: loadJsonContent('indexing_policies/voice_jobs_indexing_policy.json')
          }
          {
            name: 'voice_user_sessions'
            partitionKey: {
              paths: ['/user_id']
              kind: 'Hash'
              version: 2
            }
            defaultTtl: 2592000
            indexingPolicy: loadJsonContent('indexing_policies/voice_user_sessions_indexing_policy.json')
          }
          {
            name: 'voice_analytics'
            partitionKey: {
              paths: ['/type']
              kind: 'Hash'
              version: 2
            }
            indexingPolicy: loadJsonContent('indexing_policies/voice_analytics_indexing_policy.json')
          }
          {
            name: 'voice_activity'
            partitionKey: { paths: ['/user_id'], kind: 'Hash', version: 2 }
            defaultTtl: 2592000
            indexingPolicy: loadJsonContent('indexing_policies/voice_activity_indexing_policy.json')
          }
        ]
      }
    ]
  }
}

module logs 'modules/log_analytics.bicep' = {
  name: 'logs'
  params: {
    name: logAnalyticsName
    location: location
    tags: tags
  }
}

module insights 'modules/app_insights.bicep' = {
  name: 'appInsights'
  params: {
    name: appInsightsName
    location: location
    tags: tags
    workspaceId: logs.outputs.id
    failureAnomalyActionGroupIds: failureAnomalyActionGroupIds
    enableFailureAnomalyAlert: enableFailureAnomalyAlert
  }
}

module aiAccount 'modules/ai_account.bicep' = {
  name: 'aiAccount'
  params: {
    name: aiAccountName
    location: aiRegion
    tags: tags
    kind: 'AIServices'
    skuName: 'S0'
    customSubDomainName: aiAccountName
    allowProjectManagement: true
  }
}

module speech 'modules/speech_service.bicep' = {
  name: 'speechService'
  params: {
    name: speechAccountName
    location: speechRegion
    tags: tags
    skuName: 'S0'
    customSubDomainName: speechAccountName
  }
}

module aiAccountDeployments 'modules/ai_deployments.bicep' = {
  name: 'aiDeployments'
  params: {
    accountName: aiAccountName
    deployments: aiDeployments
  }
  dependsOn: [
    aiAccount
  ]
}

module aiProject 'modules/ai_project.bicep' = {
  name: 'aiProject'
  params: {
    projectName: aiProjectName
    foundryName: aiAccountName
    location: aiRegion
  }
  dependsOn: [
    aiAccountDeployments
  ]
}

var webAppSettings = [
  { name: 'APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL', value: 'true' }
  { name: 'APPLICATIONINSIGHTS_SDKSTATS_DISABLED', value: 'true' }
  { name: 'SONIC_ADOPTION_ENABLED', value: adoptionEnabled ? 'true' : 'false' }
  { name: 'SONIC_DIAGNOSTICS_ENABLED', value: diagnosticsEnabled ? 'true' : 'false' }
  { name: 'SONIC_RELEASE', value: releaseId }
  { name: 'AZURE_COSMOS_ENDPOINT', value: cosmosDb.outputs.endpoint }
  { name: 'AZURE_COSMOS_DB', value: cosmosDatabaseName }
  { name: 'AZURE_COSMOS_DB_PREFIX', value: cosmosDbPrefix }
  { name: 'AZURE_STORAGE_ACCOUNT_URL', value: storage.outputs.primaryEndpoints.blob }
  { name: 'AZURE_STORAGE_QUEUE_ACCOUNT_URL', value: storage.outputs.primaryEndpoints.queue }
  { name: 'AZURE_STORAGE_RECORDINGS_CONTAINER', value: recordingsContainerName }
  { name: 'AZURE_OPENAI_ENDPOINT', value: aiEndpointValue }
  { name: 'AZURE_OPENAI_DEPLOYMENT', value: aiDeploymentName }
  { name: 'AZURE_OPENAI_DEPLOYMENT_NAME', value: agentChatModel }
  { name: 'AZURE_OPENAI_API_VERSION', value: azureOpenAiApiVersion }
  { name: 'CORS_ORIGINS', value: corsOrigins }
  { name: 'ENVIRONMENT', value: environment }
  { name: 'JWT_SECRET_KEY', value: '@Microsoft.KeyVault(SecretUri=${keyVaultSecretUris.jwtSecretKey})' }
  { name: 'JWT_ALGORITHM', value: jwtAlgorithm }
  { name: 'JWT_ACCESS_TOKEN_EXPIRE_MINUTES', value: jwtAccessTokenExpireMinutes }
  { name: 'VITE_CLIENT_ID', value: microsoftClientId }
  { name: 'VITE_TENANT_ID', value: microsoftTenantId }
  { name: 'VITE_ENTRA_API_SCOPE', value: entraApiScope }
  { name: 'PASSWORD_LOGIN_ENABLED', value: string(environment == 'dev') }
  { name: 'ADMIN_PASSWORD_LOGIN_ENABLED', value: 'false' }
  { name: 'MAX_UPLOAD_SIZE_MB', value: maxUploadSizeMb }
]

var functionAppSettings = [
  // Stop blob admission before app packages are replaced.
  { name: 'AzureWebJobs.blob_trigger.Disabled', value: 'true' }
  { name: 'APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL', value: 'true' }
  { name: 'APPLICATIONINSIGHTS_SDKSTATS_DISABLED', value: 'true' }
  // Exporter providers are owned by core.telemetry, rather than auto-initialized.
  { name: 'PYTHON_APPLICATIONINSIGHTS_ENABLE_TELEMETRY', value: 'false' }
  { name: 'PYTHON_ENABLE_OPENTELEMETRY', value: 'false' }
  { name: 'OTEL_SERVICE_NAME', value: '-functions-host' }
  { name: 'OTEL_TRACES_SAMPLER', value: 'always_on' }
  { name: 'OTEL_BSP_MAX_QUEUE_SIZE', value: '512' }
  { name: 'OTEL_BSP_MAX_EXPORT_BATCH_SIZE', value: '64' }
  { name: 'OTEL_BSP_EXPORT_TIMEOUT', value: '3000' }
  { name: 'SONIC_ADOPTION_ENABLED', value: adoptionEnabled ? 'true' : 'false' }
  { name: 'SONIC_DIAGNOSTICS_ENABLED', value: diagnosticsEnabled ? 'true' : 'false' }
  { name: 'SONIC_AGGREGATION_ENABLED', value: activityAggregationEnabled ? 'true' : 'false' }
  { name: 'SONIC_LOG_WORKSPACE_ID', value: logs.outputs.workspaceId }
  { name: 'SONIC_RELEASE', value: releaseId }
  { name: 'AZURE_COSMOS_ENDPOINT', value: cosmosDb.outputs.endpoint }
  { name: 'AZURE_COSMOS_DB', value: cosmosDatabaseName }
  { name: 'AZURE_COSMOS_DB_PREFIX', value: cosmosDbPrefix }
  { name: 'AZURE_STORAGE_ACCOUNT_NAME', value: storage.outputs.name }
  { name: 'AZURE_STORAGE_ACCOUNT_URL', value: storage.outputs.primaryEndpoints.blob }
  { name: 'AZURE_STORAGE_RECORDINGS_CONTAINER', value: recordingsContainerName }
  { name: 'AZURE_STORAGE_RECORDINGS_CONTAINER_URL', value: recordingsContainerUrl }
  { name: 'AZURE_OPENAI_ENDPOINT', value: aiEndpointValue }
  { name: 'AZURE_OPENAI_DEPLOYMENT', value: aiDeploymentName }
  { name: 'AZURE_OPENAI_DEPLOYMENT_NAME', value: aiDeploymentName }
  { name: 'AZURE_OPENAI_API_VERSION', value: azureOpenAiApiVersion }
  { name: 'AZURE_OPENAI_DEFAULT_PROVIDER', value: 'responses' }
  { name: 'SPEAKER_IDENTIFICATION_MODEL', value: speakerIdentificationModel }
  { name: 'ENABLE_FAST_TRANSCRIPTION', value: enableFastTranscription }
  { name: 'ENABLE_MAI_TRANSCRIBE_2', value: string(enableMaiTranscribe2) }
  { name: 'FAST_TRANSCRIPTION_THRESHOLD_MINUTES', value: fastTranscriptionThresholdMinutes }
  { name: 'ENABLE_REASONING', value: enableReasoning }
  { name: 'REASONING_LEVEL', value: reasoningLevel }
  { name: 'AZURE_SPEECH_ENDPOINT', value: speechEndpointValue }
  { name: 'ENVIRONMENT', value: environment }
]

module plan 'modules/app_service_plan.bicep' = {
  name: 'appServicePlan'
  params: {
    name: appServicePlanName
    location: location
    tags: tags
    skuName: appServicePlanSkuName
    capacity: appServicePlanCapacity
  }
}

module func 'modules/function_app.bicep' = {
  name: 'functionApp'
  params: {
    name: functionAppName
    location: location
    tags: tags
    serverFarmId: plan.outputs.id
    storageAccountName: storage.outputs.name
    appInsightsConnectionString: insights.outputs.connectionString
    appSettings: functionAppSettings
    enabled: functionAppEnabled
    diagnosticsEnabled: diagnosticsEnabled
  }
}

module web 'modules/web_app.bicep' = {
  name: 'webApp'
  params: {
    name: webAppName
    location: location
    tags: tags
    serverFarmId: plan.outputs.id
    appInsightsConnectionString: insights.outputs.connectionString
    appSettings: webAppSettings
    appCommandLine: webAppCommandLine
  }
}

module swa 'modules/static_web_app.bicep' = {
  name: 'staticWebApp'
  params: {
    name: staticWebAppName
    location: staticWebAppLocation
    tags: tags
    backendResourceId: web.outputs.id
    backendRegion: location
    customDomains: staticWebAppCustomDomains
  }
}

module cosmosSqlRoles 'modules/cosmos_sql_roles.bicep' = {
  name: 'cosmosSqlRoles'
  params: {
    cosmosAccountName: cosmosDb.outputs.name
    principalIds: empty(migrationPrincipalId)
      ? [
          web.outputs.principalId
          func.outputs.principalId
        ]
      : [
          web.outputs.principalId
          func.outputs.principalId
          migrationPrincipalId
        ]
  }
}

module webAppRoleAssignments 'modules/role_assignments.bicep' = if (manageRoleAssignments) {
  name: 'webAppRoleAssignments'
  params: {
    principalIds: [web.outputs.principalId]
    storageAccountName: storage.outputs.name
    keyVaultName: keyVault.outputs.name
    aiAccountName: aiAccount.outputs.name
    speechAccountName: speech.outputs.name
    assignStorageRoles: true
    assignKeyVaultSecretsUser: true
    assignAIRoles: true
  }
}

module funcAppRoleAssignments 'modules/role_assignments.bicep' = if (manageRoleAssignments) {
  name: 'funcAppRoleAssignments'
  params: {
    principalIds: [func.outputs.principalId]
    storageAccountName: storage.outputs.name
    keyVaultName: keyVault.outputs.name
    aiAccountName: aiAccount.outputs.name
    speechAccountName: speech.outputs.name
    assignStorageRoles: true
    assignFunctionHostStorageRoles: true
    assignKeyVaultSecretsUser: true
    assignAIRoles: true
    assignSpeechRole: true
  }
}

module activityWorkspaceReader 'modules/activity_workspace_reader.bicep' = if (manageRoleAssignments && activityAggregationEnabled) {
  name: 'activityWorkspaceReader'
  params: {
    workspaceName: logs.outputs.name
    principalId: func.outputs.principalId
  }
}

module migrationStorageRoleAssignments 'modules/role_assignments.bicep' = if (manageRoleAssignments && !empty(migrationPrincipalId)) {
  name: 'migrationStorageRoleAssignments'
  params: {
    principalIds: [migrationPrincipalId]
    storageAccountName: storage.outputs.name
    assignStorageRoles: true
    assignStorageQueueAndTableRoles: false
    assignAIRoles: false
  }
}

output resourceGroupName string = resourceGroupName
output storageAccountName string = storage.outputs.name
output storageBlobEndpoint string = storage.outputs.primaryEndpoints.blob
output storageRecordingsContainerName string = recordingsContainerName
output storageTranscriptsContainerName string = transcriptsContainerName
output storageFunctionPackagesContainerName string = functionPackagesContainerName
output storageRecordingsContainerUrl string = recordingsContainerUrl
output storageTranscriptsContainerUrl string = '${storage.outputs.primaryEndpoints.blob}${transcriptsContainerName}/'
output cosmosEndpoint string = cosmosDb.outputs.endpoint
output cosmosAccountName string = cosmosDb.outputs.name
output cosmosDbName string = cosmosDatabaseName
output keyVaultName string = keyVault.outputs.name
output webAppName string = web.outputs.name
output functionAppName string = func.outputs.name
output webAppHostname string = web.outputs.defaultHostName
output functionAppHostname string = func.outputs.defaultHostName
output appServicePlanName string = plan.outputs.name
output appServicePlanId string = plan.outputs.id
output aiRuntimeEndpoint string = aiEndpointValue
output aiRuntimeDeploymentName string = aiDeploymentName
output aiEndpoint string = aiEndpointValue
output aiAccountName string = aiAccountName
output speechAccountName string = speechAccountName
output speechEndpoint string = speechEndpointValue
output aiApiVersion string = azureOpenAiApiVersion
output appInsightsConnectionString string = insights.outputs.connectionString
output appInsightsInstrumentationKey string = insights.outputs.instrumentationKey
output foundryHubEndpoint string = aiEndpointValue
output foundryHubName string = aiAccountName
output foundryProjectEndpoint string = aiProject.outputs.defaultEndpoint
output foundryProjectName string = aiProjectName
output swaHostname string = swa.outputs.defaultHostname
output swaName string = swa.outputs.name
