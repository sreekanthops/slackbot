# Automation API Service

**Salt has been decommissioned,  Prelude is the only Backend now**

**The Develop Branch is the Production Branch now**


# Purpose

This repository contains the implementation for the Automation API service with Prelude,
responsible for providing the following gRPC APIs:

- [oculus.automation.DirectLink](https://github.ibm.com/nettools/oculus-api-protos/tree/master/oculus.automation)
- [oculus.automation.transit.TransitDeviceConfigService](https://github.ibm.com/nettools/oculus-api-protos/tree/master/oculus.automation/transit)

# Dependencies

Explicitly list dependencies of a service. Ideally, list the _service name_ of a dependencies, e.g. `sso-proxy`, `tsdb-cluster-data`, `prelude-sdk`, `ibm-cloud-sdk-core` etc.

| Dependency Name | Notes |
| --- | --- |
| prelude_internal | Prelude Master/Cube |
| tsdb-data-cluster-## | Used for getting TGR billing metrics |

# Example GRPC Calls

These are a list of example calls to the automation-api using [grpcurl](https://github.com/fullstorydev/grpcurl/releases)

[Automation API GRPCurl Examples](./automation-api-grpcurl-examples.md)

# Automation-API Deployment Checks

This page has a list of commands you can run in production to check the deployment of automation-api.

[Deployment Check Commands](./automation-api-check-cmds.md)

# Prelude Tricks

[Prelude Tricks and Tips](./prelude-tricks.md)

# DL and Transit Certificates and API URLs

For pre-prod TGW uses:

```
          endpoint: "api-private-staging.loberathebeara.com:443"
          dial_authority: "api.oculus-staging.softlayer.local"
```

For production TGW uses:

```
          endpoint: "api-private.loberathebeara.com:443"
          dial_authority: "api.oculus.softlayer.local"
```       

This issue shows the Certs they were given to enable TLS on their end.
https://github.ibm.com/nettools/road-map/issues/5908#issuecomment-53644449


# Troubleshooting

1. The logs can be easily searched by querying the **request id** which failed with TGR/DL Teams in Kibana. This way we will know where the code failed and what is the problem faced. The below logs can be observed when the TGR/DL teams report an error.

- [Logs for Automation-API](https://logs-sm.oculus-staging.softlayer.local/app/discover#/?_g=(filters:!(),refreshInterval:(pause:!t,value:0),time:(from:now-15m,to:now))&_a=(columns:!(message),filters:!(),index:'451d7990-057a-11ea-baf1-abb8937bc85b',interval:m,query:(language:kuery,query:%22automation-api.dal13%22),sort:!()))
- [Logs for Prelude-Internal Container](https://logs-sm.oculus-staging.softlayer.local/app/discover#/?_g=(filters:!(),refreshInterval:(pause:!t,value:0),time:(from:now-15m,to:now))&_a=(columns:!(message),filters:!(),index:'451d7990-057a-11ea-baf1-abb8937bc85b',interval:auto,query:(language:kuery,query:%22prelude_internal.dal13%22),sort:!(!('@timestamp',asc))))


2. List all known failure scenarios and how to investigate and resolve them.

| Problem Description | Resolution |
| --- | --- |
| TGR/DL says they are seeing random failures | Get X-Request-ID from Customer. Search for the X-Request-ID in the logs. Read bottom to top to see life of request (they do retries so it may be multiple requests). Is the device in the request (may have to ask which device) in the same DC the request came in? If not, you should see a log with "redirect request". Find the device info and add them to the prelude internal container. If not, then check the Automation-API that received the original request. Are their any recent "redirect requests". Do you see recent Consul KV related logs for it? If not, restart the single container (see PROCEDURES below). Same goes for if the request doesn't transition to "config-management-network-devices-dltgr" |
| TGR/DL says they are seeing errors | Get X-Request-ID from Customer. Search for the X-Request-ID in Kibana links above. Find a large JSON object (the last one) with the response from Prelude. Copy and paste it to them. Reach out to the Prelude Development Team if assistance needed |
| Automation-API acceptance testing fails with Prelude after customer sees errors | Check if the device in the request (may have to ask which device) in the same DC the request came in? Find the device info from SSOT and add them to the prelude internal container (see PROCEDURES below) |
| Automation-API acceptance testing sees plethora of logs | The code has not exited properly, redeployingg would only help for a while, debug if the code is still running and check the prelude_internal kibana logs if automation-api is actually making a request or is that a psuedo call |

3. After getting the x-request-id we can run the same scenario into prelude-internal containers from staging like this

Login into Staging and get the prelude auth token like below

```
curl -k -X 'POST'   \
'https://prelude-internal.service.dal13.consul:8443/api/v1/auth/login'   \
-H 'accept: application/json'   \
-H 'Content-Type: application/x-www-form-urlencoded'  \
 -d 'grant_type=&username=<YOU_STAGING_USERNAME>&password=<YOU_STAGING_PASSWORD>&scope=&client_id=&client_secret='
```

Running a prelude job eg RENDER Endpoints, you can find all the updated endpoints in

- [Prelude Swagger UI](https://prelude.oculus-staging.softlayer.local/docs#)

```
curl -k -X 'POST' \
  'https://prelude-internal.service.dal13.consul:8443/api/v1/config/render?job_name=test_933&template=services%2F<YOUR_TEMPLATE_PATH>&full_config=false&n=<YOUR_HOSTNAME>' \
  -H 'accept: application/json' \
  -H 'Authorization: Bearer <YOUR_BEARER_TOKEN_FROM_ABOVE_COMMAND>' \
  -H 'Content-Type: application/json' \
  -d '{
   "template_data":<JOB_TEMPLATE_DATA>
   }
}'
```

Getting the job status ( Replace : with %3A )

```
curl -k -X 'GET' \
  'https://prelude-internal.service.dal13.consul:8443/api/v1/jobs/job/<YOUR_JOB_ID_FROM_ABOVE_COMMAND>' \
  -H 'accept: application/json' \
  -H 'Authorization: Bearer <YOUR_BEARER_TOKEN>'

```

Get the JOB Prelude Output

```
curl -k -X 'GET' \
  'https://prelude-internal.service.dal13.consul:8443/api/v1/jobs/job/<YOUR_JOB_ID_FROM_ABOVE_COMMAND>/output?start=0&limit=50' \
  -H 'accept: application/json' \
  -H 'Authorization: Bearer <YOUR_BEARER_TOKEN>
  '
```

Get the JOB logs directly without logging in

```
curl -X 'GET' \
  'https://prelude-internal.service.dal13.consul:8443/api/v1/jobs/job/<YOUR_JOB_ID_FROM_ABOVE_COMMAND>/logs' \
  -H 'accept: application/json' \
  -H 'Authorization: Bearer <YOUR_BEARER_TOKEN>'
```

Reading logs after logging in to the prelude_internal container ( See PROCEDURES below )

```
less var/log/prelude/prelude.log
```


# Ports

List any listening ports here in an ordered manner.

| Port and Protocol | Description |
| --- | --- |
| TCP/5606 | Listening for incoming API requests |

# Jenkins Projects

List all Jenkins projects for building and deploying the code in this repo here.

| Project | Description |
| --- | --- |
| [Deploy automation-api v2 pre-prod](https://cicd.oculus.softlayer.local/job/nettools/job/0-oculus/job/Deploy%20automation-api%20v2%20pre-prod/) | Production deploy job. Deploys to every non-core DC |
| [Build automation-api](https://cicd.oculus-staging.softlayer.local/job/nettools/job/0-oculus/job/Build%20automation-api/) | Staging. Main build job for Prod and Staging |
| [Deploy automation-api](https://cicd.oculus-staging.softlayer.local/job/nettools/job/0-oculus/job/Deploy%20automation-api/) | Staging deploy job. Deploys to every non-core DC. You can also test it using the Multi Configuration Parameter Deployment, just have to select *automation-api-test*. It exhausts 2 ports on the staging. |

# Deployment

Deploying to Automation-API test:
1. Deploy the build job by putting a tag and your branch. After it succeeds
2. Run the deploy job with version your_custom_tag and job version automation-api-test
3. Then you can check the job on controllercore01 (staging) 
```
sudo nomad status -region dal13 automation-api-test.dal13
```
4. We can now see if deployment is failed or pending or running.
5. if status of the allocation stays in pending
6. If a job deploy fails you can check Kibana for the logs of the last 5-10 minutes. (See TROUBLESHOOTING above). Try to find the error, fix it and rebuild and redeploy

# Secrets

List all Vault secrets used by this service. The purpose of this section is disaster recovery: there must be sufficient information to rebuild a service's vault secrets in the event of Vault data loss.

| Path | Field | Value | Notes |
| --- | --- | --- | --- |
| secrets/job/automation-api |sse_username | string | The username for Prelude API login.|
| secrets/job/automation-api |sse_password | string | The password for Prelude API login.|
| secrets/job/automation-api |prelude_api_endpoint | URL | The base URL for the Prelude API |
| secrets/job/automation-api |oculus_jwk | JSON | A JSON Blob containing the public JWK used for authenticating JWTs |
| secrets/job/automation-api |snmp_community| string | The SNMP community string for DirectLink metrics gathering (TEMPORARY)|


The vault policy needed by nomad is contained in [vault-policies](./vault-policies).


# Procedures
1. To add devices onto Prelude-Internal Container:

- Log into the api container for prelude

```
sudo -E nomad status -region dal13 prelude_internal.dal13
Allocations
ID        Node ID   Task Group    Version  Desired  Status   Created    Modified
087e6cba  2deea2c9  prelude-api   0        run      running  3h41m ago  3h33m ago
0b407aff  2deea2c9  prelude-data  0        run      running  19d8h ago  19d8h ago
```
```
sudo -E nomad exec -i -t -region dal13 087e6cba bash 
```
- Then we can add the devices to the inventory file like this:

```
ipython
```

```
import json 
inv = json.load(open('/srv/data/inv_hosts.json', 'r'))
new_devices = {'LAB-xcr01.dal09': {'name': 'LAB-xcr01.dal09',
  'connection_options': {},
  'groups': ['lab', 'dal09', 'juniper', 'junos'],
  'data': {'host': 'LAB-xcr01.dal09',
   'role': 'lab',
   'site': 'dal09',
   'device_type': 'MX80',
   'vendor': 'juniper',
   'proxy_type': 'junos',
   'ip': '10.0.148.228',
   'software_version': 'unknown'},
  'hostname': '10.0.148.228',
  'port': 22,
  'username': 'admin',
  'password': '',
  'platform': 'junos'},
 }
inv.update(new_devices)
json.dump(inv, open('/srv/data/inv_hosts.json', 'w'))
exit()
```

- Then restart the api-server in the container

```
supervisorctl restart api\_server:\*
```

- Then gather the facts for the new devices while you are logged into the prelude container.

```
facts -n LAB-xcr01.dal09
facts -n LAB-xcs01a.lab0907
facts -n LAB-xcs01b.lab0907
facts -n LAB-xcs01.dal09
```

2. To restart a single container:

- `nomad status -region={{DC OF CONTAINER}} automation-api.{{DC OF CONTAINER`
- `nomad status {{ALLOCID}}`
  - **NOTE:** You will have to figure out which allocation is for the container index you are looking for
- `nomad alloc stop {{ALLOCID}}`
- `nomad status {{ALLOCID}}`
  - Should transition to "dead" after a the logs (in nomad status output) show a signal being sent.
- `nomad status -region={{DC OF CONTAINER}} automation-api.{{DC OF CONTAINER`
  - Should now see a new allocation

3. How to find the information on devices to add into Prelude-internal Container:

Here's an example to add tgr03_dal13 if the device is found missing by the customers.

- The username/password is in vault in the secret 

```
vault kv get secret/job/salt-box/
```

- You can login to the salt container can copy the info from the device's pillar file to a dictionary

```
sudo nomad status -region dal13  config-management.dal13.network-devices-dltgr
sudo nomad exec -i -t -region dal13 df58d698 bash
bash-4.4$ cat /srv/pillar/tgr03_dal13.sls 
#!json
{
    "minion_id": "tgr03.dal13",
    "proxy": {
        "proxytype": "napalm",
        "host": "198.18.188.246",
        "username": "salt_nettools",
        "password": "",
        "driver": "iosxr",
        "always_alive": false
    }
}bash-4.4$ cat /srv/pillar/tgr04_dal13.sls                                                                                                      #!json
{
    "minion_id": "tgr04.dal13",
    "proxy": {
        "proxytype": "napalm",
        "host": "198.18.188.247",
        "username": "salt_nettools",
        "password": "",
        "driver": "iosxr",
        "always_alive": false
    }
}
```


## Build Process
The automation API service is built from a single Dockerfile contained in the root of this repository.
The Dockerfile also clones the prelude-sdk git repositories to 
The Dockerfile is a multi-stage build that handles building dependencies,
and generating server/client code from the protobuf definition inside the builder stage.

Once dependencies are built and generated code is generated, the results are copied to a new, cleaner,
image for use in production.

## Development
This repo comes equipped with a `docker-compose.yml` which can be used to build and run containers to both
host the gRPC services,
as well as run gRPC clients to test the hosted services.

Most, if not all, gRPC services hosted by this API service will need access to a deployment of the Prelude
Enterprise API in order to create, and run, prelude jobs.

### Disable UnTested Services
You can disable untested services by adding 

```python
context.set_code(grpc.StatusCode.UNIMPLEMENTED)
```

To the context that is passed into the method of the untested action. 

For example, from the file `transitservice/service.py` we disabled this method in the `TransitDeviceConfigService` class.

```python
    def RemoveAllConfig(self, req, context, render_only):
        # Set due to untested
        context.set_code(grpc.StatusCode.UNIMPLEMENTED)
        return transitservice_pb2.RemoveAllConfigResponse()
```

## Configuration
Configuration of this service occurs via the `config.json` file in the working directory of the running
service.
An example of this JSON file can be found in this repository.
Valid contents of this configuration can be found below:

| Field Name          | Description                                | Example | Client/Server | Required |
| ------------------- | ------------------------------------------ | ------- | ------------- | -------- |
| GRPC_PORT           | The numeric port to serve gRPC services on | 50051   | Both          | YES      |
| GRPC_TIMEOUT        | The maximum time to wait for gRPC response | 120     | Client        | NO       |
| GRPC_ENABLE_RETRIES |                                            | 1       | Client        | NO       |
| TLS_CERTIFICATE     | Path to the CRT used for mTLS              | /foo.crt| Both          | YES      |
| TLS_PRIVATE_KEY     | Path to the KEY used for mTLS              | /foo.key| Server        | YES      |
| LOG_FORMAT          | Format to use for logging (json or text)   | json    | Server        | NO       |
| LOG_LEVEL           | Minimum log level to emit                  | info    | Server        | NO       |
| PRELUDE_API_USERNAME| Username for Prelude Enterprise API        | root    | Server        | YES      |
| PRELUDE_API_PASSWORD| Password for Prelude Enterprise API        | ******* | Server        | YES      |
| SALT_JOB_TIMEOUT_SEC| Number of seconds to wait for job results  | 60      | Server        | NO       |
| JWK_PATH            | Path to the JWK used to validate JWTs      | /foo.jwk| Server        | YES      |
| CLIENT_JWT          | A JWT used for auth against the server     | /foo.jwt| Client        | YES      |
| SNMP_COMMUNITY      | The SNMP community used by the temporary DL2 metrics API | foo | Server | YES   |
| VALID_AUDIENCES     | A list of valid audiences for the JWTs     | ["grpc.reflection.v1alpha.ServerReflection"] | Server | YES | 

## Setting Up Local Development Environment

- Python3.8
- Pull down protos to `protos/` directory:
  - Run: `make`
  - If you are working with updated Protos, make sure the version in the `Makefile` matches the release version in [oculus-api-protos](https://github.ibm.com/nettools/oculus-api-protos) repository. If a release is not available, merge new proto changes and create a [Release](https://github.ibm.com/nettools/oculus-api-protos/releases)
- Run the following, to pull build the protos

```
RUN python -m grpc_tools.protoc \
           -I ./protos \
           --python_out=./directlink \
           --grpc_python_out=./directlink \
           protos/directlink.proto

RUN python -m grpc_tools.protoc \
           -I ./protos \
           --python_out=./transitservice \
           --grpc_python_out=./transitservice \
           protos/transitservice.proto
```

## Setting up your environment for Smoke/Acceptance Testing

### Install Packages

- Install pytest: `pip install -U pytest`
- Install all the packages required for the Automation API: `pip install -r ./requirements.txt`

### Setup Environment

- Create a file `staging-test-setup.sh` (do the same for Prod: `prod-test-setup.sh`)
- Contents of the file:

```
#Creds
export OCULUS_API_JWT='{{JWT TOKEN}}'
export OCULUS_CA_CERT={{PATH TO CA BUNDLE}}/staging-ca-bundle.pem
export OCULUS_API_ENDPOINT={{API URL}:443

#Fix GRPC DNS ISSUE:

export GRPC_DNS_RESOLVER=native

#export OCULUS_API_PLAINTEXT=1

export OCULUS_TEST_DO_ACCEPTANCE=1
export OCULUS_TEST_DO_SNMP=1
export OCULUS_TEST_DO_TGR_BILLING=1

#export OCULUS_TEST_XCR
#exprot OCULUS_TEST_XCS
#export OCULUS_TEST_TGR
```

**Important Notes**

- OCULUS_API_JWT: For staging/production, please reach out to Paul Lilly
- OCULUS_CA_CERT: Pull the CAs from thycotic or Alerts-UI. There is also a Ansible playbook to create these

### Running Smoke/Acceptance Test

- Source the environment setup script: `. ./staging-test-setup.sh`
- Run the test: `pytest -v tests/test_acceptance.py`
- Successful Output:

```
PS C:\Users\SaiChetanG\automation-api> pytest -v -rP tests/test_acceptance.py
==================================================== test session starts =====================================================
platform win32 -- Python 3.9.2, pytest-6.2.3, py-1.10.0, pluggy-0.13.1 -- c:\users\saichetang\appdata\local\programs\python\python39\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\SaiChetanG\automation-api
collected 41 items

tests/test_acceptance.py::TestTGR::test_RemoveAllConfig PASSED                                                          [  2%]
tests/test_acceptance.py::TestTGR::test_SetCustomSpokePrefixLimit PASSED                                                [  4%]
tests/test_acceptance.py::TestTGR::test_SpokeSetup PASSED                                                               [  7%]
tests/test_acceptance.py::TestTGR::test_SpokeSetup_with_gre_tunnel PASSED                                               [  9%]
tests/test_acceptance.py::TestTGR::test_SpokeTeardown PASSED                                                            [ 12%]
tests/test_acceptance.py::TestTGR::test_SpokeTeardown_with_gre_tunnel PASSED                                            [ 14%]
tests/test_acceptance.py::TestTGR::test_TGSetup PASSED                                                                  [ 17%]
tests/test_acceptance.py::TestTGR::test_TGTeardown PASSED                                                               [ 19%]
tests/test_acceptance.py::TestTGR::test_zCapacityUsed PASSED                                                            [ 21%]
tests/test_acceptance.py::TestTGR::test_zGetAllGatewayEgressCountersByTGR PASSED                                        [ 24%]
tests/test_acceptance.py::TestTGR::test_zGetGatewayEgressCountersByTGR PASSED                                           [ 26%]
tests/test_acceptance.py::TestTGR::test_zGetRTRTD PASSED                                                                [ 29%]
tests/test_acceptance.py::TestTGR::test_zGetTotalSharedWindow PASSED                                                    [ 31%]
tests/test_acceptance.py::TestDirectLink::test_BGPSummaryRequest PASSED                                                 [ 34%]
tests/test_acceptance.py::TestDirectLink::test_ConfigXCSMacSec PASSED                                                   [ 36%]
tests/test_acceptance.py::TestDirectLink::test_ConfigXCSMacSec_BadCommand PASSED                                        [ 39%]
tests/test_acceptance.py::TestDirectLink::test_ConfigXCSMacSec_DeleteAll PASSED                                         [ 41%]
tests/test_acceptance.py::TestDirectLink::test_ExecuteBadCommand PASSED                                                 [ 43%]
tests/test_acceptance.py::TestDirectLink::test_ExecuteCommand PASSED                                                    [ 46%]
tests/test_acceptance.py::TestDirectLink::test_GetLinkStatus PASSED                                                     [ 48%]
tests/test_acceptance.py::TestDirectLink::test_GetRouterEgressCounters PASSED                                           [ 51%]
tests/test_acceptance.py::TestDirectLink::test_ModifyBFDXCR PASSED                                                      [ 53%]
tests/test_acceptance.py::TestDirectLink::test_ModifyBGPPeerASNXCR PASSED                                               [ 56%]
tests/test_acceptance.py::TestDirectLink::test_ModifyBGPSubnetXCR PASSED                                                [ 58%]
tests/test_acceptance.py::TestDirectLink::test_ModifyGatewayTypeXCR PASSED                                              [ 60%]
tests/test_acceptance.py::TestDirectLink::test_ModifyMD5XCR PASSED                                                      [ 63%]
tests/test_acceptance.py::TestDirectLink::test_ModifySpeedXCR PASSED                                                    [ 65%]
tests/test_acceptance.py::TestDirectLink::test_SetupBFDXCR PASSED                                                       [ 68%]
tests/test_acceptance.py::TestDirectLink::test_SetupMD5XCR PASSED                                                       [ 70%]
tests/test_acceptance.py::TestDirectLink::test_SetupVirtualconnection_classic PASSED                                    [ 73%]
tests/test_acceptance.py::TestDirectLink::test_SetupVirtualconnection_vpc PASSED                                        [ 75%]
tests/test_acceptance.py::TestDirectLink::test_SetupXCR PASSED                                                          [ 78%]
tests/test_acceptance.py::TestDirectLink::test_SetupXCS_Connect PASSED                                                  [ 80%]
tests/test_acceptance.py::TestDirectLink::test_SetupXCS_Dedicated PASSED                                                [ 82%]
tests/test_acceptance.py::TestDirectLink::test_TeardownBFDXCR PASSED                                                    [ 85%]
tests/test_acceptance.py::TestDirectLink::test_TeardownMD5XCR PASSED                                                    [ 87%]
tests/test_acceptance.py::TestDirectLink::test_TeardownVirtualconnection_classic PASSED                                 [ 90%]
tests/test_acceptance.py::TestDirectLink::test_TeardownVirtualconnection_vpc PASSED                                     [ 92%]
tests/test_acceptance.py::TestDirectLink::test_TeardownXCR PASSED                                                       [ 95%]
tests/test_acceptance.py::TestDirectLink::test_TeardownXCS_Connect PASSED                                               [ 97%]
tests/test_acceptance.py::TestDirectLink::test_TeardownXCS_Dedicated PASSED                                             [100%]

============================================== 41 passed in 1312.85s (0:21:52) ===============================================
```

### Static Analysis, Bandit Check And Bandit Pre-Commit Hooks.

**Bandit** is used to check for security vulnerabilities. Please run the following in your development environment.

```bash

pip install bandit
pip install pre-commit

# Install pre commit hook
pre-commit install
```
pre-commit install will install all precommit hooks. Including one that scans this projects dependencies for vulnerabilities. see **dependency-check-pre-commit-hook.sh**

The docker build will fail if new problems are detected since the last **baseline.json** file was generated. [See banditTest.sh](banditTest.sh)

You can always test building the docker file with

```
docker build --build-arg GIT_AUTH_TOKEN=yourgithubtoken -t automation-api -f Dockerfile .
```

If for some reason you want to disable the running of bandit on build you can provide the argument `DISABLED_BANDIT_ARG` to anything except `'false'`.

For example,

```
docker build --build-arg DISABLED_BANDIT_ARG=true  --build-arg GIT_AUTH_TOKEN=yourgithubtoken -t automation-api -f Dockerfile .
```

If you find vulnerabilities and they need to be ignored, you can generate a new **baseline.json** file with the following command 

```bash

bandit -f json -o baseline.json \
        --exclude "tests/*" $(git ls-files)
```

#### Run Bandit Locally

You can run bandit locally the same way it's run in the Dockerfile with the following command.

```
bandit -b baseline.json -r "$(git ls-files)"
```

#### Bandit Pre-Commit Hook

after you have ran `pip install pre-commit && pre-commit install`. Bandit will check any files you have staged before you can commit. This precommit hook will prevent you from commiting any changes with new security vulnerabilities. 

You can always check the pre-commit hook with the following command,

```

pre-commit run --all-files --show-diff-on-failure
```

##  OWASP Dependency Check

The build process includes a Dependency Check for new security vulnerabilities. [You can read more about it here](https://owasp.org/www-project-dependency-check/).

The **baseline.db** file is responsible for keeping up with known security vulnerabilities we don't care about.  You can view it's contents with any
sqlite viewer/editor such as [sqlite browser](https://sqlitebrowser.org/). 

It's generated and checked with a python script you can view here [OWASP-dependency-check](https://github.ibm.com/nettools/OWASP-dependency-check)

#### Add new vulnerabilities to db

If you would like to add a new vulnerability to the db you can use the script in docker to do so. The steps are as follows,

1. `cd automation-api`
2. `docker run  -it -v $(pwd):/test -w=/test registry.ng.bluemix.net/ibm_iaas_nettools/base/owasp-dependency-check /bin/bash` This mounts the current directory into a container that has our script.
3. `dependency-check --format JSON --enableExperimental --out . --scan /test` Generates a new json file with your new security issues.
4. `checkit.py -n dependency-check-report.json` Generates a db file or updates an existing db file bassed on the new json report.

That's it, the build should now have a passing grade.
