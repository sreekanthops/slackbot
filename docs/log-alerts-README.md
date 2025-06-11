# log-alerts

# Purpose


Log-alert is a  Kapacitor-based service that processes incoming Network Device syslogs and generates alerts which are written back to [tsdb-cluster-data](https://github.ibm.com/nettools/tsdb-cluster-meta). These metrics are used for monitoring and alerting of our platform and services.

# kapacitor-syslog
This repository contains all of the configuration files, Docker files and Nomad job files needed to run Kapacitor on Oculus.

Important Configuration Information
=======

1. Uses Nomad/Consul Templating to place kapacitor.conf in `/etc/kapacitor/kapacitor.conf`
2. Just upgraded to 1.4.0 so that we can use live TickScript editing and logging
3. Under InfluxDB, these point to the 2 Data Nodes: `urls = ["http://influxdb-data-1.service.OCULUS_DC.consul:8086", "http://influxdb-data-1.service.OCULUS_DC.consul:8086"]`
4. Alert Configuration:

```
[[httppost]]
    endpoint = "alerts-api"
    url = "https://alerts-api-http.service.core.consul:5608/alert"
    {{ with secret "secret/job/alerts-api/production" }}
    headers = { Authorization = "Bearer {{ .Data.token }}", Content-type = "application/json" }
    {{ end }}
    row-template-file = "/etc/kapacitor/alerts-api-alert-create.html"
```

5. Template for the message sent to alerts-api: alerts-api-alert-create.html
- This is mounted in at build time to `/etc/kapacitor/` directory
6. Uses Port `9095`


# Dependency Chain


## Builld Dependency Chain

```
/library/ubi8-minimal
scratch
  |__ /base/kapacitor
```

## Runtime Dependency Chain

| Dependency Name | Notes |
| --- | --- |
| [tsdb-cluster-data](https://github.ibm.com/nettools/tsdb-cluster-meta) | influxdb cluster.


# Locations

Explicitly list the location(s) where this service should run.

```
All Datacenters (not core)
```
# Troubleshooting

List all known failure scenarios and how to investigate and resolve them.

| Problem Description | Resolution | Escalation Path | Suggested Urgency |
| --- | --- | --- | --- |
| Default | - | SRE | High; This is important to generate alerts. |

### Running docker container

Build docker image with

`docker build -t log-alerts .`

Assuming you have a file called cluster.id and a file called kapacitor.conf with the needed information contained in each you can run the docker container in the root directory with,


```
docker run -v ${PWD}/cluster.id:/var/lib/kapacitor-different/cluster.id -v ${PWD}/kapacitor.conf:/etc/kapacitor/kapacitor.conf -it log-alerts
```

### Slack Messages
Some events send alerts to the slack channel `transit-gateway-escalations` They use the template `slack_alerts.tick`. The webhook url is defined in vault `secret/slack/nettools/log-alerts-notification-webhook-url`.

Example,

```
[cmccarthy@controllercore01 (STAGING) ~]$ vault kv get secret/slack/nettools/log-alerts-notification-webhook-url
===== Data =====
Key        Value
---        -----
channel    #DisabledInStaging
urlhook    "transit-gateway-escalations"

```

These are intentionally left bare in staging.

### Testing

### Local Development Testing


In this repo, you will find a Docker Compose environment. While we want to test with real data flowing, we also want to make sure the container itself will start. When a ticksript, config or anything being loaded into kapacitor is syntactically incorrect, kapacitor (log-alerts) will fail to start. For testing ngdc set env var TEST_KAPACTOR_LOAD_DIR as /etc/kapacitor/load-ngdc

Lets Test!


- Required ports. These ports need to be available locally:
  - InfluxDB: 8086
  - Kapacitor (log-alerts): 9095

```
docker-compose up -d --build kapacitor influxdb input-data
docker-compose logs -f log-alerts
```

Further testing:

Edit `testing/testdata.json`, adding another object to the Array:

```
{
  "Id": Next incremental ID (int),
  "Name":     "TICKSCRIPT-FILE-NAME-TEST1 (then in the data, put in where Alert_text gets its text from so that alert-out can find it)",
  "Data":     "Either grab from final-ingest-syslog topic of kafka or build it",
  "Expected": "You can either populate it or run this and look at the logs of alert-out"
}
```

Then run:

```
docker-compose up alert-out
```

Using the test data, alert out will send a UDP msg to input-data which will send it to InfluxDB. The subscription (how we use in Oculus) with Kapacitor will get the data to Kapacitor. If your rule works, it will fire and alert-out will get a message containing the json data from kapacitor. Alert-out will compare that to your test data "Expected" and fail or pass accordingly. This is a good opportunity to allow it to tell you what its getting and then add the expected entry.

- Note, all quotes must be escaped that are inside the outer containing quotes. `\"`

- If at anypoint you run into errors with the compose environment (network issues...etc) or are done and want to remove it:

```
docker-compose down -rmi all
```

### Staging Log Ingestion Testing

Currently, logs only flow from Dal13 into Staging. Therefore, in order to send some test alerts, you will need to be sure of the following:

- Logged into utilitydal1301
- The device in your test log is in [Staging Netbox](https://netbox.oculus-staging.softlayer.local/)
- **IMPORTANT:** Be sure to alert NRE in the #iaas-nre slack channel for every distinct alert you plan on producing. Be alert to their updates during testing.

You can pull a log entry from one of the local log files in `/var/log/devices/` or you can craft your own. A few examples:

```
echo "<174> Mar 27 215:49:42 tgr01.dal13 8560: 10.0.13.117 0/RSP0/ADMIN0:Mar  6 02:49:42.893 UTC: shelf_mgr[4495]: %INFRA-SHELF_MGR-5-CARD_INSERTION : Location: 0/0, Serial #: FOC2307N8FZ" | nc -u -w1 utilitydal1301 514
echo "<174> Mar 27 15:09:47 tgr01.dal13 386: 10.0.13.26 RP/0/RSP0/CPU0:Mar 24 03:09:47.957 UTC: BM-DISTRIB[1263]: %PKT_INFRA-ERRDIS-6-ERROR_DISABLE : HundredGigE0/0/0/20: Error disabling due to reason: bundle-down" | nc -u -w1 utilitydal1301 514
echo "<174> Mar 27 15:49:42 tgr01.dal13 8560: 10.0.13.117 0/RSP0/ADMIN0:Mar  6 02:49:42.893 UTC: shelf_mgr[4495]: %INFRA-SHELF_MGR-5-CARD_INSERTION : Location: 0/0, Serial #: FOC2307N8FZ" | nc -u -w1 utilitydal1301 514
echo "<174> Mar 27 15:09:47 tgr01.dal13 386: 10.0.13.26 RP/0/RSP0/CPU0:Mar 24 03:09:47.957 UTC: BM-DISTRIB[1263]: %PKT_INFRA-ERRDIS-6-ERROR_DISABLE : HundredGigE0/0/0/20: Error disabling due to reason: bundle-down" | nc -u -w1 utilitydal1301 514
echo "<165>Apr  8 16:15:28 bcs24a.sr01.dal13 Ebra: %LINEPROTO-5-UPDOWN: Line protocol on Interface Ethernet51/1, changed state to up" | nc -u -w1 utilitydal1301 514
```

**IMPORTANT:** These commands will create logs in both Production and Staging. Clear productions immediately!

This will ensure the following:

- Log-Ingest service is ingesting rsyslog data and placing them on`ingest_syslogs_netdevice` kafka topic
- Data-Enhancer is able to pull from kafka `ingest_syslogs_netdevice` topic, parse and enhance your log, then publish to `final_syslogs_netdevice` topic
- Log-delivery-tsdb job is pulling from `final_syslogs_netdevice` and sending to influxdb logs database
- Log-Alerts tickscripts for this log is functional
- Alerts-API is functional
- You see a new alert in the Alerts-UI

When you are done, resolve the test alert in both Production and Staging with a proper journal/note entry:

```
This alert was for testing purposes
```

Let NRE know you have completed testing in the #iaas-nre slack channel.

### Recently changed Log-Alert Tickscripts from XinY to basic

The following script were recently changed to use the template `xiny_syslog_alert` from `basic_syslog_alert`

1. Juniper-JUNOS-CHASSISD-CHASSISD_BLOWERS_SPEED_FULL.yaml
2. Cisco-NXOS-ETHPORT-IF_SFP_WARNING.yaml
3. Juniper-JUNOS-MIB2D-SNMP_TRAP_LINK_DOWN-CRIT.yaml
4. Cisco-NXOS-ETHPORT-IF_DOWN_NONE.yaml
5. cisco-lineproto-updown.yaml
6. CISCO-NXOS-ETHPORT-IF_DOWN_ERROR_DISABLED.yaml
7. Cisco-NXOS-ETHPORT-IF_DOWN_LINK_FAILURE.yaml
8. CISCO-NXOS-COPP-COPP_DROPS2.yaml
9. CISCO-NXOS-ETHPORT-IF_DOWN_INACTIVE-CRIT.yaml
10. ARISTA-EOS-FRU-FAN_INSERTED.yaml
11. CISCO-NXOS-ETHPORT-IF_DOWN_INACTIVE-WARN.yaml
12. ARISTA-EOS-ETH-HOST_FLAPPING.yaml
13. Juniper-JUNOS-BFDD-BFDD_TRAP_SHOP_STATE_DOWN.yaml
14. CISCO-NXOS-ETHPORT-IF_DOWN_CFG_CHANGE.yaml
15. Cisco-NXOS-COPP_DROPS2.yaml
16. Cisco-NXOS-L2FM-L2FM_MAC_MOVE.yaml
17. Cisco-NXOS-ETHPORT-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN.yaml
18. Cisco-NXOS-ETHPORT-IF_DOWN_INITIALIZING.yaml
19. Cisco-NXOS-ETHPORT-IF_DOWN_ADMIN_DOWN.yaml
20. Arista-EOS-LINEPROTO-UPDOWN-CRIT.yaml
21. Juniper-JUNOS-XMCHIP.yaml


# Jenkins Projects

| Project | Description |
| --- | --- |
| [Deploy log-alerts](https://cicd.oculus.softlayer.local/job/nettools/job/1-platform/job/Deploy%20log-alerts/configure) | Production Deploy Job |
| [Deploy log-alerts](https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-platform/job/Deploy%20log-alerts/) | Staging  Deploy Job |
| [ Build log-alerts](https://cloud.ibm.com/devops/toolchains/dcc74bb2-1c09-4a5e-9efa-d91f1140766e?env_id=ibm:yp:us-south) | Build project for this repo's Dockerfile |
| [Build base kapacitor](https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-base/job/Build%20base%20kapacitor/) | Build project for this repo's Dockerfile | 
| [Library ubi8 ubi-minimal](https://cicd.oculus-staging.softlayer.local/job/nettools/job/1-library/job/Library%20ubi8%20ubi-minimal/) | Dependent library image |

# Secrets

List all Vault secrets used by this service. The purpose of this section is disaster recovery: there must be sufficient information to rebuild a service's vault secrets in the event of Vault data loss.




# Resources

List any helpful external (or internal) resources here.

| Resource | Description |
| --- | --- |
| [log-alerts](https://github.ibm.com/nettools/log-alerts/blob/master/examples/README.md) | Tickscripts in load examples |

