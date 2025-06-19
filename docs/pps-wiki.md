# Purpose
A monthly documented view of our open listening ports.

# Least Functionality (Ports, Protocols and Service) Report

Least Functionality (Ports, Protocols and Service) guidance can be found here: https://pages.github.ibm.com/ibmcloud/Security/architectural_review/least-functionality.html

- Service Name (CRN): oculus
- Reviewer: Eileen Liu
- Review Date: April 17, 2025
- Purpose (_select one_): 
   - [x] Monthly Review
   - [ ] Security Review

# Wiki 
Original Wiki Page
https://github.ibm.com/nettools/documentation/wiki/Least-Functionality-Review-PPS

## [NGDC Exposed Ports and Services](https://github.ibm.com/nettools/documentation/wiki/NGDC-Oculus-Exposed-Ports-and-Services)

Review [NGDC Exposed Ports and Services](https://github.ibm.com/nettools/documentation/wiki/NGDC-Oculus-Exposed-Ports-and-Services) document and update it to reflect any changes to the Cilium policies in the NGDC production, staging, or integration environments.
1. Login into the corresponding NGDC jump hosts in production, staging, or integration environments. You can request access to these jump hosts via AccessHub: https://github.ibm.com/nettools/documentation/wiki/Access-request-for-Oculus-resources-using-Access-Hub#10-ngdc-network-access-management-the-application-is-used-to-control-access-to-the-ngdc-network

```
(venv) eileenzliu@Eileens-MacBook-Pro templates %  pag login --iaas-env ngdc --target-env development --target-deployment qz5-ngdc-int
2025/05/13 11:54:54 Opening w3id OIDC auth endpoint in default browser
2025/05/13 11:54:54 If browser window does not open automatically, open it by clicking on the link: https://login.w3.ibm.com/oidc/endpoint/default/authorize?client_id=MDJjMDU4OGEtZDdjNy00&redirect_uri=https%3A%2F%2Fbastion-api-ngdc-int.softlayer.local%3A443%2Fapi%2Fv1%2Fprovider%2Fredirect_uri%3Fuuid%3D96644778-7e1e-4387-8387-b56f0e2a7483&response_type=code&scope=openid
2025/05/13 11:54:54 Fetching login details...

 Tenant URL:              https://login.w3.ibm.com
 Logged in as:            Eileen Liu
 User email:              eileenzliu@ibm.com
 Access groups:           [...]
 Client Roles:            [...]
 Valid until:             2025-05-13 20:55:14.120396 +0000 UTC [valid for 1.00 hours]

2025/05/13 11:55:15 User login successful for Eileen Liu with provider:w3id
```

```
(venv) eileenzliu@Eileens-MacBook-Pro templates % pag ssh --connect 198.18.0.131 --ticketing-system snow --ticket-id CHG10797801
Welcome to Ubuntu 22.04.4 LTS (GNU/Linux 5.15.0-1057-ibm-gt x86_64)

IBM's internal systems must only be used for conducting IBM's business or for purposes authorized by IBM management

Use is subject to audit by IBM management at any time.


Nextgen Mcdvm Node.
Edge Node: False
Edge Node IP: 1.1.1.1
HOST IP: 1.1.1.1
Mgmt IP: 198.18.0.131

Region: mzone
Environment Type: management

Nextgen Base Image Version:
To see what versions of Nextgen Releases are deployed please /etc/genesis/release_bundles


 * Documentation:  https://help.ubuntu.com
 * Management:     https://landscape.canonical.com
 * Support:        https://ubuntu.com/pro

This system has been minimized by removing packages and content that are
not required on a system that users do not log into.

To restore this content, you can run the 'unminimize' command.
Welcome to nettools-b
"
-- WARNING --
This system is for the use of authorized users only. Individuals
using this computer system without authority or in excess of their
authority  are subject to having all their activities on this system
monitored and recorded by system personnel. Anyone using this
system expressly consents to such monitoring and is advised that
if such   monitoring reveals possible evidence of criminal activity
system personal may provide the evidence of such monitoring to law
enforcement officials."
Last login: Wed Apr  9 22:01:33 2025 from 198.18.1.20
```
2. Retrieve all the Cilium policies in the NGDC environment

```
eileenzliu_ibm_com@nettools-b:~$ kubectl -n network-monitoring get cnp
NAME                                                         AGE
app-network-monitoring-citrix-ic-citrix-ingress-controller   46d
automation-api                                               89d
c3po                                                         89d
cache-device-info                                            89d
data-delivery                                                89d
dlc-dns-policy                                               56d
dlc-network-policy                                           56d
log-alerts                                                   89d
logger-agent                                                 89d
metrics-alerts                                               89d
metrics-exporter-ngse-192-168-0-120                          50d
ngdc-radius                                                  89d
ngdc-rsyslog                                                 89d
redis-sync                                                   89d
snitch-master                                                89d
snitch-redis                                                 89d
snitch-syslog-worker                                         89d
snitch-worker                                                89d
sso-proxy                                                    89d
tac-plus                                                     89d
tsdb-cluster                                                 7d2h
tsdbbackup-cnp                                               27d
user-service                                                 89d
```
3. Get the detailed Cilium policies for each service

```
eileenzliu_ibm_com@nettools-b:~$ kubectl -n network-monitoring get cnp sso-proxy -o json
{
    "apiVersion": "cilium.io/v2",
    "kind": "CiliumNetworkPolicy",
    "metadata": {
        "annotations": {
            "kubectl.kubernetes.io/last-applied-configuration": "{\"apiVersion\":\"cilium.io/v2\",\"kind\":\"CiliumNetworkPolicy\",\"metadata\":{\"annotations\":{},\"name\":\"sso-proxy\",\"namespace\":\"network-monitoring\"},\"spec\":{\"egress\":[{\"toEndpoints\":[{\"matchLabels\":{\"app.kubernetes.io/name\":\"openldap\",\"io.kubernetes.pod.namespace\":\"openldap\"}}]},{\"toCIDRSet\":[{\"cidr\":\"100.126.24.4/32\"}]}],\"endpointSelector\":{\"matchLabels\":{\"app\":\"sso-proxy\"}},\"ingress\":[{\"fromEndpoints\":[{\"matchLabels\":{\"app\":\"hivemind\",\"io.kubernetes.pod.namespace\":\"network-ncs\"}}]},{\"fromEndpoints\":[{\"matchLabels\":{\"app\":\"odyssey\",\"io.kubernetes.pod.namespace\":\"network-ncs\"}}]},{\"fromEndpoints\":[{\"matchLabels\":{\"app\":\"user-service\"}}]},{\"fromCIDRSet\":[{\"cidr\":\"198.18.1.20/32\"}]},{\"fromCIDRSet\":[{\"cidr\":\"198.18.3.231/32\"}]}]}}\n"
        },
        "creationTimestamp": "2025-02-13T06:05:30Z",
        "generation": 3,
        "name": "sso-proxy",
        "namespace": "network-monitoring",
        "resourceVersion": "110715914",
        "uid": "284d10ef-aa6a-4bce-8afc-99c01460b51c"
    },
    "spec": {
        "egress": [
            {
                "toEndpoints": [
                    {
                        "matchLabels": {
                            "app.kubernetes.io/name": "openldap",
                            "io.kubernetes.pod.namespace": "openldap"
                        }
                    }
                ]
            },
            {
                "toCIDRSet": [
                    {
                        "cidr": "100.126.24.4/32"
                    }
                ]
            }
        ],
        "endpointSelector": {
            "matchLabels": {
                "app": "sso-proxy"
            }
        },
        "ingress": [
            {
                "fromEndpoints": [
                    {
                        "matchLabels": {
                            "app": "hivemind",
                            "io.kubernetes.pod.namespace": "network-ncs"
                        }
                    }
                ]
            },
            {
                "fromEndpoints": [
                    {
                        "matchLabels": {
                            "app": "odyssey",
                            "io.kubernetes.pod.namespace": "network-ncs"
                        }
                    }
                ]
            },
            {
                "fromEndpoints": [
                    {
                        "matchLabels": {
                            "app": "user-service"
                        }
                    }
                ]
            },
            {
                "fromCIDRSet": [
                    {
                        "cidr": "198.18.1.20/32"
                    }
                ]
            },
            {
                "fromCIDRSet": [
                    {
                        "cidr": "198.18.3.231/32"
                    }
                ]
            }
        ]
    },
    "status": {}
}
```

```
eileenzliu_ibm_com@nettools-b:~$ kubectl -n network-monitoring describe cnp c3po
Name:         c3po
Namespace:    network-monitoring
Labels:       <none>
Annotations:  <none>
API Version:  cilium.io/v2
Kind:         CiliumNetworkPolicy
Metadata:
  Creation Timestamp:  2025-02-13T06:09:06Z
  Generation:          1
  Resource Version:    93088800
  UID:                 796f9c49-7cf9-4c81-b7c3-f29823683e3b
Spec:
  Egress:
    To FQD Ns:
      Match Pattern:  api-internal-staging.loberathebeara.com
  Endpoint Selector:
    Match Labels:
      App:  c3po
  Ingress:
    From Endpoints:
      Match Labels:
        App:  log-alerts
    From Endpoints:
      Match Labels:
        App:  metrics-alerts
Status:
Events:  <none>

eileenzliu_ibm_com@nettools-b:~$ kubectl -n network-monitoring describe cnp sso-proxy
Name:         sso-proxy
Namespace:    network-monitoring
Labels:       <none>
Annotations:  <none>
API Version:  cilium.io/v2
Kind:         CiliumNetworkPolicy
Metadata:
  Creation Timestamp:  2025-02-13T06:05:30Z
  Generation:          3
  Resource Version:    110715914
  UID:                 284d10ef-aa6a-4bce-8afc-99c01460b51c
Spec:
  Egress:
    To Endpoints:
      Match Labels:
        app.kubernetes.io/name:       openldap
        io.kubernetes.pod.namespace:  openldap
    To CIDR Set:
      Cidr:  100.126.24.4/32
  Endpoint Selector:
    Match Labels:
      App:  sso-proxy
  Ingress:
    From Endpoints:
      Match Labels:
        App:                          hivemind
        io.kubernetes.pod.namespace:  network-ncs
    From Endpoints:
      Match Labels:
        App:                          odyssey
        io.kubernetes.pod.namespace:  network-ncs
    From Endpoints:
      Match Labels:
        App:  user-service
    From CIDR Set:
      Cidr:  198.18.1.20/32
    From CIDR Set:
      Cidr:  198.18.3.231/32
Status:
Events:  <none>
```
4. Compare the current policies with the existing document and update the document to reflect any changes to the Cilium policies in the NGDC production, staging, or integration environments

## Classic Network Scanning and Validation

Ports scanning is done by the Q-Radar team via Nessus scanners. We've requested that team schedule a daily scan. The results can be found https://w3sccv2.sos.ibm.com/ or by requesting the report from the Q-Radar team.

Access to https://w3sccv2.sos.ibm.com/ is through AccessHub. [SOS Team Docs can be found here](https://pages.github.ibm.com/SOSTeam/SOS-Docs/sca/Login-Access/)

1. Access [AccessHub](https://ibm.idaccesshub.com/ECMv6/request/requestHome)
2. At the time of writing this, our c-code is `softlayer_network` which makes our Brand (BU): BU213
3. Requesting Access in AccessHub:
- Select **Request New Access**
- Search "SOS IDMgt" and click **Request New Account**
- On the "Select Access" screen:
  - "Account Name": Input your IBM Email minus everything after the "@" (ex: For John.Doe@ibm.com, enter John.Doe)
  - "1. Account Details": Should have your country code and "User" for Account Type
  - "2. Select Brand": **BU213-softlayer_network**
  - Page should now show groups and ability to **Add**. Click **Add**
    - Click **Select** next to the item for 
      - Name: BU213-softlayer_network-SOS-SecurityCenter
      - Description: Provides access to the Security Center tool offered by SOS Team
    - Click **Done**
  - Next to the new group, provide "Business Justification"
  - Click **Review**
- On the "Request Review" screen, re-add the Business Justification
- Click the checkbox and then **Submit**
4. Wait for approval form the "Next Approver".
5. Once approved, you will get an email from AccessHub. Follow the instructions provide in the email (reset the given password).
6. Once you have your login information, go to one of the [links found in their documentation](https://pages.github.ibm.com/SOSTeam/SOS-Docs/sca/Login-Access/).
7. TBD

Once you have the scan, check the ports against the ports below if any new ports add them to the list. Next steps:

For each new port:
1. Take the below steps to understand what is is 
- If you think it may be Kafka, here is some documentation: [Kafka Port Descriptions](https://ibm.ent.box.com/folder/120538942043)
2. Debug:
- On the host where the port is listening:
```
# See the process running using the port
sudo netstat -tnpl | grep {{{PORT}}

# See more information about the process using the port
sudo ps -fp {{ PID }}

# Use lsof to list all listening TCP
sudo lsof -nP -iTCP -sTCP:LISTEN

# Use lsof to list all listening UDP
sudo lsof -nP -iTCP -sUDP:LISTEN
```
3. Once you have identified the service/application using the port, update the list below and request review and approval from architecture and security team members.
 
## Ports & Protocols

-	Port Scanner Evidence Link: https://ibm.ent.box.com/folder/151711047984
-	Approved Port List Link: _insert here (if different than the ports documented in the Least Functionality guidance)_

_Please document whether the port/protocol has been reviewed and validated as `Approved`.  If action is required to remove that port, please include a link to the remediation GHE issue._

### Information System (Service)

#### Edge Nodes and Computes
1. [Oculus Approved Open Ports](https://github.ibm.com/nettools/documentation/wiki/Oculus-Approved-Open-Ports)
2. [Transient Ports](https://github.ibm.com/nettools/documentation/wiki/Transient-Ports)

#### Management

| Port | Protocol | Service | Function | Approved / Remediation GHE issue |
| --- | --- | --- | --- | --- | 
| 80 | tcp | IPMI | Accessing IPMI Consul | Approved |
| 443 | tcp | IPMI | Accessing IPMI Consul | Approved |
| 623 | udp | IPMI | IPMI Tool required port | Approved |
| 3520/5900 | tcp | IPMI | KVM | Approved |





### External Information System (Third Party Service)

#### Ingress

| Port | Protocol | Service | Function | Approved / Remediation GHE issue |
| --- | --- | --- | --- | --- | 
| 80 | tcp | Edge-Gateway | None, port is denied | Approved |
| 443 | tcp | Edge-Gateway | Ingress point of external api/ui calls | Approved |

#### Egress

| Port | Protocol | Service | Function | Approved / Remediation GHE issue |
| --- | --- | --- | --- | --- | 
|  |  |  |  |  |

## [DDos Rules](https://github.ibm.com/nettools/documentation/wiki/Oculus-DDos-rules)
## [Iptables Rules](https://github.ibm.com/nettools/documentation/wiki/Oculus-Security-Configuration-Iptables)
