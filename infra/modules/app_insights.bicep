param name string
param location string
param tags object = {}
param workspaceId string
param applicationType string = 'web'
param failureAnomalyActionGroupIds array = []
param enableFailureAnomalyAlert bool = false

var useLocalActionGroup = enableFailureAnomalyAlert && empty(failureAnomalyActionGroupIds)

resource failureAnomalyActionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (useLocalActionGroup) {
  name: '${name}-smart-detection'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'CBriefAlerts'
    enabled: true
    armRoleReceivers: [
      {
        name: 'Monitoring Contributor'
        roleId: '749f88d5-cbae-40b8-bcfc-e573ddc772fa'
        useCommonAlertSchema: true
      }
      {
        name: 'Monitoring Reader'
        roleId: '43d0d8ad-25c7-4714-9337-8ba259a9fe05'
        useCommonAlertSchema: true
      }
    ]
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: name
  location: location
  kind: 'web'
  tags: tags
  properties: {
    Application_Type: applicationType
    WorkspaceResourceId: workspaceId
    IngestionMode: 'LogAnalytics'
    SamplingPercentage: 100
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource failureAnomalyAlert 'Microsoft.AlertsManagement/smartDetectorAlertRules@2021-04-01' = if (enableFailureAnomalyAlert || !empty(failureAnomalyActionGroupIds)) {
  name: 'Failure Anomalies - ${name}'
  location: 'global'
  properties: {
    description: 'Failure Anomalies notifies you of an unusual rise in the rate of failed HTTP requests or dependency calls.'
    state: 'Enabled'
    severity: 'Sev3'
    frequency: 'PT1M'
    detector: {
      id: 'FailureAnomaliesDetector'
    }
    scope: [appInsights.id]
    actionGroups: {
      groupIds: useLocalActionGroup ? [failureAnomalyActionGroup.id] : failureAnomalyActionGroupIds
    }
  }
}

output id string = appInsights.id
output name string = appInsights.name
output connectionString string = appInsights.properties.ConnectionString
output instrumentationKey string = appInsights.properties.InstrumentationKey
