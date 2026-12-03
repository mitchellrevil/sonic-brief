// Azure RBAC role assignments for managed identity access to Storage and AI services

param principalIds array = []
param storageAccountName string
param aiAccountName string = ''
param speechAccountName string = ''
param keyVaultName string = ''
param assignStorageRoles bool = true
param assignStorageQueueAndTableRoles bool = true
param assignFunctionHostStorageRoles bool = false
param assignAIRoles bool = true
param assignSpeechRole bool = false
param assignKeyVaultSecretsUser bool = false

// Reference existing storage account
resource storageAccount 'Microsoft.Storage/storageAccounts@2023-01-01' existing = if (assignStorageRoles) {
  name: storageAccountName
}

resource aiAccount 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = if (assignAIRoles && !empty(aiAccountName)) {
  name: aiAccountName
}

resource speechAccount 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = if (assignSpeechRole && !empty(speechAccountName)) {
  name: speechAccountName
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = if (assignKeyVaultSecretsUser && !empty(keyVaultName)) {
  name: keyVaultName
}

// Built-in Azure RBAC Role Definition IDs
var storageBlobDataContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var storageBlobDataOwnerRoleId = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
var storageQueueDataContributorRoleId = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
var storageTableDataContributorRoleId = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
var storageAccountContributorRoleId = '17d1049b-9a84-46fb-8f53-869881c3d3ab'
var cognitiveServicesUserRoleId = 'a97b65f3-24c7-4388-baec-2e87135dc908'
var cognitiveServicesSpeechUserRoleId = 'f2dc8367-1007-4938-bd23-fe263f013447'
var keyVaultSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'

// Assign Storage Blob Data Contributor role
resource storageBlobRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (principalId, i) in principalIds: if (assignStorageRoles) {
  name: guid(storageAccount.id, principalId, storageBlobDataContributorRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageBlobDataContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

// Identity-based AzureWebJobsStorage needs Blob Data Owner for host coordination
// and Storage Account Contributor to read blob service properties.
resource storageBlobOwnerRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignStorageRoles && assignFunctionHostStorageRoles) {
  name: guid(storageAccount.id, principalId, storageBlobDataOwnerRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageBlobDataOwnerRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

resource storageAccountContributorRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignStorageRoles && assignFunctionHostStorageRoles) {
  name: guid(storageAccount.id, principalId, storageAccountContributorRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageAccountContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

// Assign Storage Queue Data Contributor role so identities can access Storage Queues
resource storageQueueRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (principalId, i) in principalIds: if (assignStorageRoles && assignStorageQueueAndTableRoles) {
  name: guid(storageAccount.id, principalId, storageQueueDataContributorRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageQueueDataContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

resource storageTableRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignStorageRoles && assignStorageQueueAndTableRoles) {
  name: guid(storageAccount.id, principalId, storageTableDataContributorRoleId)
  scope: storageAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageTableDataContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

resource aiRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignAIRoles && !empty(aiAccountName)) {
  name: guid(aiAccount.id, principalId, cognitiveServicesUserRoleId)
  scope: aiAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', cognitiveServicesUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

// Keep the assignment name derived from IaC inputs. If a manually-created
// equivalent assignment exists with another GUID, remove it once before
// deployment so this declaration remains the owner of the live assignment.
resource speechRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignSpeechRole && !empty(speechAccountName)) {
  name: guid(speechAccount.id, principalId, cognitiveServicesSpeechUserRoleId)
  scope: speechAccount
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', cognitiveServicesSpeechUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]

resource keyVaultSecretsUserRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for principalId in principalIds: if (assignKeyVaultSecretsUser && !empty(keyVaultName)) {
  name: guid(keyVault.id, principalId, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]


