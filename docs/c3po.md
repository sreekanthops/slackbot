# C3PO
# Purpose

This service purpose in Oculus is to take in 3rd party application alerts, such as Appneta, Kentik and Thousand Eyes, and transform them in to alerts to be sent to the Alerts-API.

# Dependencies

Explicitly list dependencies of a service. Ideally, list the _service name_ of a dependencies, e.g. `sso-proxy`, `tsdb-cluster-data`, etc.

| Dependency Name | Notes |
| --- | --- |
| [HTTP-Ingester](https://github.ibm.com/nettools/http-ingester) | In order to have alerts reach the bus for this service to pick up, the consul kv entry for http-ingester needs to be updated for the endpoint. `config/jobs/http-ingester`: Object `("route": "/ingest/{{SERVICE}}", "topic": "oculus.ingest.{{SERVICE}}", "description": "{{SHORT DESCRIPTION OF THE SERVICE AND ITS PURPOSE}}")` |
| [Alerts-API Proto](https://github.ibm.com/nettools/oculus-api-protos/blob/master/oculus/alerts.proto) | When this file (alerts.proto) is updated, depending on the update it may break the code for this service. We will need to update this if so |
| [Envoy aka Edge-Gateway](https://github.ibm.com/nettools/oculus-infrastructure-config/blob/master/ansible/roles/envoy/templates/envoy.yaml.j2) | Will need to be updated with any new service endpoints pointing them to http-ingester service |
| [Oculus-Infrastructure-Config](https://github.ibm.com/nettools/oculus-infrastructure-config/blob/master/ansible/roles/docker/templates/sysconfig/iptables-docker.j2) | IPTables will need to be updated to allow traffic for the service through to Oculus |

# Troubleshooting

List all known failure scenarios and how to investigate and resolve them.

| Problem Description | Resolution |
| --- | --- |
| Permission Denied | JWK token expired. Generate a new one and update the vault secret. Reach out to the Dev Team. |
| Alerts-API send failures | Check the health of the Alerts-API |
| Can't establish reach topics | Check kafka health in core. TODO: Make this more specific when we have a log for it (hopefully never!)|

# Production Readiness Exceptions

If, during Production Readiness Review (PRR), the reviewers agreed to make an exception to a requirement then it must be documented here.

| Exception Description | Reason |
| --- | --- |
| NA | NA |

# Ports

List any listening ports here in an ordered manner.

| Port and Protocol | Description |
| --- | --- |
| None | None |

# Volumes

List any external volumes here in an ordered manner.

| Path | Description |
| --- | --- |
| NA | NA |

# Jenkins Projects

List all Jenkins projects for building and deploying the code in this repo here.

| Project | Description |
| --- | --- |
| [Library: namely protoc-all:1.20_0](https://cicd.oculus-staging.softlayer.local/job/nettools/job/0-oculus/job/Library%20namely%20protoc-all%201.20_0/) | Used for the the build of the proto files |
| [Build](https://cicd.oculus-staging.softlayer.local/job/nettools/job/0-oculus/job/Build%20c3po/) | Used to build the job |
| [Deploy Staging](https://cicd.oculus-staging.softlayer.local/job/nettools/job/0-oculus/job/Deploy%20c3po/) | Deploy job for Staging |
| [Deploy Production]() | Deploy job for Production |

# Secrets

List all Vault secrets used by this service. The purpose of this section is disaster recovery: there must be sufficient information to rebuild a service's vault secrets in the event of Vault data loss.

| Path | Field | Value | Notes |
| --- | --- | --- | --- |
| oculus/nettools/serviceids/c3po/alerts-api | alerts_api_token | Generated via alerts-api | Refer the **HTTP Tokens** section in [this](https://github.ibm.com/nettools/documentation/wiki/Secret-rotation:-Alerts-API-tokens) page to renew |
| oculus/nettools/serviceids/c3po/kafka/client | user/password | -- | Managed externally, used for connecting to kafka |
| oculus/nettools/serviceids/c3po/http-token | http_token | 32 char random alpha-numeric string | -- |
| secret/oculus | oculus_jwk_pub | -- | Managed externally, used for token based authentication |

C3PO secrets and their respective rotation strategies are documented [here](https://github.ibm.com/nettools/documentation/wiki/Secret-rotation:-c3po).

# Procedures

Make sure the http-ingester kv entry for this service is updated [See Dependencies](#Dependencies). Example (Appneta):

```
{"route":"/ingest/appneta","topic":"oculus.ingest.alerts.appneta","description":"For Ingesting AppNeta Alerts"}
```

# Resources

List any helpful external (or internal) resources here.

| Resource | Description |
| --- | --- |
| [AppNeta Event Integration](https://docs.appneta.com/event-integration.html) | Alert structures are found here. |

# Configuring 3rd Party Services

## AppNeta

For Appneta, we can't utilize the Observer API configuration due to our Load Balanced DNS endpoints. Due to this, AppNeta has had to place a proxy (on their side) in between and will need to update observer information. With that being said, information to provide them:

```
Endpoint: https://api.loberathebeara.com/ingest/appneta?t={{TOKEN}}
```

Once they have configured, configure the observer found on their [API Page](https://ibm-cloud.pm.appneta.com/api/swagger/#!/observer/onGet)

```
[
  {
    "url": "https://ibm-cloud.pm.appneta.com:9443/observer-redirect/ingest/appneta?t={{REDACTED TOKEN}}",
    "testEvents": false,
    "seqEvents": true,
    "sqaEvents": true,
    "webAlertEvents": false,
    "networkChangeEvents": false,
    "blacklisted": false
  }
]
```
**NOTE:** Currently, this observer is configured under Paul Lilly's account. We need to create a service account and add it there.

## ThousandEyes

For ThousandEyes we have to set environment variable OCULUS_C3PO_THOUSANDEYES_TOKENFILE. It is required to make API call 
in order to populate alertsAPI Resource field. ThousandEyes Alert [API Page](https://developer.thousandeyes.com/v6/alerts/#/alertdetail) references either BGP Monitor(s) or Agent(s), events on these entities actually trigger a ThousandEyes Alert.
Subsequent calls to [Agents](https://api.thousandeyes.com/v6/agents.json) or [BGP Monitors](https://api.thousandeyes.com/v6/bgp-monitors.json) allow to get BGP Monitor IP Address or Target for Test for Enterprise Agent. For non-Enterprise agent we have 
to further investigate how to define alertsAPI Resource. 

**NOTE:** Currently, ThousandEyes ingester is configured under Ilia Rassadin's account. We need to create a service account and add it there.


## Kentik

The Kentik portal allows them to send us data through a webhook. A policy must be hooked up to a webhook which sends data
to the loberathebeara URL appropriate for the environment and includes a JWT for the ingest pipeline in the URL as a parameter.

There are working examples in the portal here: https://portal.dfw1.kentik.com/alerting-admin/notifications/25

# Development

To test in staging, requests can be submitted to the staging version of the endpoint: https://api-staging.loberathebeara.com/ingest/{route name}?t={token}
The route names are in Consul KV: https://consul.oculus-staging.softlayer.local/ui/core/kv/config/jobs/http-ingester/edit
A token to send requests can be created using the token service inside the user service. The list of audiences in the token must include the "topic" from the Consul KV entry mentioned above.
A post with no authentication and a JSON body will submit the request to the http-ingest service and get to C3PO if the route and token are valid.

## Protobuffers

To make the protobuffers locally, set the GIT_AUTH_TOKEN and PROTOC_INCLUDE environment variables.
GIT_AUTH_TOKEN: user token from github which is also exported as the GIT_AUTH_USER environment variables in other places
PROTOC_INCLUDE: path to the protobuffer libraries. Seems to also require a padding space at the front

## Disable Kafka

To disable kafka monitoring set the environment variable **NEXTGEN** to `TRUE`

## Tekton
