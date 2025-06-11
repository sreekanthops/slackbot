# Purpose

Elastalert is a tool developed by Yelp to perform alerts on Elasticsearch data. It serves as a free alternative to X-Pack which is the native Elastic method of alerting on ingested data.

# log-alerts-self-monitoring

This repository contains all of the configuration files, Docker files and Nomad job files needed to build log-alerts-self-monitoring based on the ElastAlert image to provide log-based alerting for self-monitoring.

# Requesting a Rules Change

This is primarily for folks outside of the Platform team: if you are bringing up a new microservice and it can emit logs that need to result in alerts, create an issue in this repo and follow the issue template that it comes with.

# Rules 

Elastalert functions by writing rules files per the documentation (see the References section); we place them in the [rules directory of this repo](/rules). Those then get copied in during the Docker build process.

# Volumes

| Volume Path | Purpose | 
| --- | --- | 
| /etc/localtime | Timezone for logging |
| local/elastalert.yaml | Config file |
| secrets/elastalert.cert | Elastalert Certificate file |
| secrets/elastalert.key | Key file |
| secrets/ca.cert | CA cert file |
| secrets/io_error.yml | I/O Error file |
| secrets/pdns-exabgp-route-lost.yml |  |
| secrets/pdns-exabgp-route-restored.yml |  |
| secrets/pdns-rate-limit-alert.yml |  |
| secrets/nomad-tcp-connection-lost.yml |  |

# Dependency Chain

## Build Dependency Chain
```
ibm_iaas_nettools/library/ubi8/ubi-minimal
  | ibm_iaas_nettools/pipeline/elastalert
    | ibm_iaas_nettools/pipeline/log-alerts-self-monitoring
```

# Locations
```
All Datacenters
```
# Jenkins Projects

## Production

| Project | Description |
| --- | --- |
| https://cicd.oculus.softlayer.local/job/nettools/job/1-platform/job/Deploy%20log-alerts-self-monitoring/ | Production Jenkins Deploy Project |

## Staging

| Project | Description |
| --- | --- |
| https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-platform/job/Build%20elastalert/  | Staging Jenkins Build Project for ElastAlert |
| https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-platform/job/Build%20log-alerts-self-monitoring/  | Staging Jenkins Build Project for log-alerts-self-monitoring |
| https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-platform/job/Deploy%20log-alerts-self-monitoring/ | Staging Jenkins Deploy Project for log-alerts-self-monitoring |

## Vault Secrets

| Vault Path | Field | Value | Secret Length | Secret Dictionary |
| --- | --- | --- | --- | --- |
| oculus/nettools/serviceids/elasticsearch/clients/elastalert_oculus | user | nettoolsadmin | - | - |
| oculus/nettools/serviceids/elasticsearch/clients/elastalert_oculus | password | (Generated) | 32 | Alphanumeric |
| oculus/nettools/serviceids/log-alerts-self-monitoring/pagerduty/platform | key | (Generated) | 30 | Alphanumeric |
| oculus/nettools/serviceids/log-alerts-self-monitoring/alerts-api/self-monitoring | token |  | - | - |
| oculus/nettools/configurations/log-alerts-self-monitoring/slack/pdns| urlhook  | - | - | - |
| oculus/nettools/configurations/log-alerts-self-monitoring/slack/pdns | urlhook | - | - | - |
| oculus/nettools/configurations/log-alerts-self-monitoring/slack/pdns | urlhook | - | - | - |
| oculus/nettools/configurations/log-alerts-self-monitoring/hierarchical-alert-grouping/notifier | urlhook | - | - | - |


# Writing a New Rule

Refer to the [wiki page for writing a new rule](https://pages.github.ibm.com/nettools/documentation/sre-self-monitoring-creating-new-elastalert-rule.html).

# Resources

| Resource | Description |
| --- | --- |
| [Elastalert Github](https://github.com/Yelp/elastalert) | Github link to Elastalert |
| [Elastalert Documentation](https://elastalert.readthedocs.io/en/latest/) | Documentation details for Elastalert |

Test tekton1
