using './main.bicep'

param environment = 'prod'
param manageRoleAssignments = true
param location = 'uksouth'
param enableFailureAnomalyAlert = true
param corsOrigins = readEnvironmentVariable('COMMUNITY_BRIEF_CORS_ORIGINS', '')
param storageCorsAllowedMethods = [
  'GET'
  'HEAD'
  'OPTIONS'
  'PUT'
  'DELETE'
]
param appServicePlanSkuName = 'B3'
param appServicePlanCapacity = 1
param functionAppEnabled = false
param aiRegion = 'swedencentral'

param entraApiScope = readEnvironmentVariable('VITE_ENTRA_API_SCOPE')
param jwtSecretKey = readEnvironmentVariable('JWT_SECRET_KEY')
param microsoftClientId = readEnvironmentVariable('VITE_CLIENT_ID')
param microsoftTenantId = readEnvironmentVariable('VITE_TENANT_ID')
