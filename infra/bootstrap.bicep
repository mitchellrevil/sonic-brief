targetScope = 'subscription'

param environment string
param appName string = 'cbrief'
param location string = 'uksouth'

var resourceGroupName = 'rg-${appName}-${location}-${environment}-001'

resource resourceGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: {
    app: appName
    environment: environment
  }
}

output resourceGroupName string = resourceGroup.name
