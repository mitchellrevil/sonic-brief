using './main.bicep'

param environment = 'staging'
param location = 'uksouth'
param corsOrigins = ''
param aiRegion = 'swedencentral'
param functionAppEnabled = false

param entraApiScope = readEnvironmentVariable('VITE_ENTRA_API_SCOPE')
param jwtSecretKey = readEnvironmentVariable('JWT_SECRET_KEY')
param microsoftClientId = readEnvironmentVariable('VITE_CLIENT_ID')
param microsoftTenantId = readEnvironmentVariable('VITE_TENANT_ID')
