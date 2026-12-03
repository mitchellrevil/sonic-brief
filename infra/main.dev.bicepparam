using './main.bicep'

param environment = 'dev'
param manageRoleAssignments = true
param location = 'uksouth'
param enableFailureAnomalyAlert = true
param corsOrigins = readEnvironmentVariable('COMMUNITY_BRIEF_CORS_ORIGINS', 'http://localhost:3000,http://127.0.0.1:5173')
param storageCorsAllowedMethods = [
  'GET'
  'HEAD'
  'OPTIONS'
  'PUT'
  'DELETE'
]
param aiRegion = 'swedencentral'
param additionalAiDeployments = [
  {
    name: 'gpt-6.1-terra'
    modelName: 'gpt-6.1-terra'
    modelVersion: '2026-10-26'
    skuName: 'DataZoneStandard'
    capacity: 250
  }
  {
    name: 'gpt-6.2-sol'
    modelName: 'gpt-6.2-sol'
    modelVersion: '2026-11-17'
    skuName: 'DataZoneStandard'
    capacity: 250
  }
  {
    name: 'gpt-6-luna'
    modelName: 'gpt-6-luna'
    modelVersion: '2026-09-22'
    skuName: 'DataZoneStandard'
    capacity: 250
  }
]

param entraApiScope = readEnvironmentVariable('VITE_ENTRA_API_SCOPE')
param jwtSecretKey = readEnvironmentVariable('JWT_SECRET_KEY')
param microsoftClientId = readEnvironmentVariable('VITE_CLIENT_ID')
param microsoftTenantId = readEnvironmentVariable('VITE_TENANT_ID')
