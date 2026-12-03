// Dedicated Speech resource. Keep transcription capacity separate from the
// Sweden Central AI Foundry account so regional Speech throttling can be
// mitigated independently.
param name string
param location string = 'northeurope'
param tags object = {}
param skuName string = 'S0'
param customSubDomainName string = name
param publicNetworkAccess string = 'Enabled'
param disableLocalAuth bool = false

resource account 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: name
  location: location
  tags: tags
  kind: 'SpeechServices'
  sku: {
    name: skuName
  }
  properties: {
    customSubDomainName: customSubDomainName
    disableLocalAuth: disableLocalAuth
    publicNetworkAccess: publicNetworkAccess
  }
}

output id string = account.id
output name string = account.name
output endpoint string = account.properties.endpoint
