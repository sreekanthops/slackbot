Alerts Api
-------

### Introduction

Originally, a simplified reimplementation of [alerta](https://github.com/guardian/alerta) in golang. Now, has been enhanced to fit the needs and requirements of Oculus.

---
### API Endpoints

In order to access these endpoints, you must utilize the Oculus API url which will send traffic through Envoy.

| Endpoint | Method | Purpose | Body/Query Options |
| --- | --- | --- | --- |
| `/v1/alerts` | POST | Create a new alert | Alert contents. See [Test Alert](#test-alert) |
| `/v1/alerts/{alertid}` | DELETE | Delete alert by ID | |
| `/v1/alerts/{alertid}` | GET | Get alert by ID | |
| `/v1/alerts/list` | GET | Get a list of alerts | See [Alert List Options](#alert-list-options) |
| `/v1/alerts/count` | GET | Get alert count grouped by priority | |
| `/v1/alerts/environments` | GET | Get list of environments | |
| `/v1/alerts/groups/{group}` | GET | Get alerts in group by group name | |
| `/v1/alerts/services` | GET | Get list of services | |
| `/v1/alerts/{alertid}` | PATCH | Update an existing alert | See [Alert Update Options](#alert-update-options) |
| `/v1/alerts/history/{alertId}` | GET | Get list of history events associated with given alert id (may contain events from other alerts as well) | See [Alert History Options](#alert-history-options) |
| `/v1/help/events/{event}` | GET | Get help by Event | |
| `/v1/blackouts` | POST | Create a new blackout | Alert contents. See [Test Blackout](#test-blackout) |
| `/v1/blackouts/{blackoutid}` | DELETE | Delete blackout by ID | |
| `/v1/blackouts/{blackoutid}` | GET | Get blackout by ID | |
| `/v1/blackouts/list` | GET | Get a list of blackouts | See [Blackouts List Options](#blackouts-list-options) |
| `/v1/blackouts/{blackoutid}` | PATCH | Update an existing blackout | See [Blackouts Update Options](#blackouts-update-options) |
| `/v1/alerts/rootNodes` | GET | Get list of root nodes (no alert data) | See [Alert Tree Options](#alert-tree-options) |
| `/v1/alerts/tree/{rootNodeName}` | GET | Get one full alert tree (nodes and alerts) | See [Alert Tree Options](#alert-tree-options) |
| `/v1/alerts/tree/describe/{rootNodeName}` | GET | Get all nodes in a single tree (no alert data) | See [Alert Tree Options](#alert-tree-options) |
| `/v1/alerts/tree/node/{nodeName}/alerts` | GET | Get alerts assigned to one node | See [Alert Tree Options](#alert-tree-options) |
| `/v1/alerts/tree/nodes/alerts` | POST | Get alerts assigned to all nodes in provided list. List of full node paths must be in the post data | See [Alert Tree Options](#alert-tree-options) |

#### Blackouts Important Note

Timestamps should be submitted to the API in RFC3339 format. (Ex: `2019-06-09T17:11:30.318Z`)

#### Alert List Options

- Usage:
    - Append to URL:PORT/ENDPOINT a `?` then options joined by `&` if multiple.
  - Query Options:
    - plimit: Limit the amount of results
      - Example: `plimit=1000`
    - status: List of required status'
      - Example: `status=open,unknown,ack,assign,silenced`
    - environment: Set if only need alerts from one environment
      - Example: `environment=test`
    - user: Set if only need alerts from one user
      - Example: `user=johnd`

#### Alert Update Options

- Body: There are various configurations for update an alert see below
  - Update "status"
    - subject: REQUIRED, set to `status`
    - value: REQUIRED, set to new status
    - comment: set to a description/purpose of the change
    - ackDuration: if status is "ack", set a duration in milliseconds
  - Update "Assigned User"
    - subject: REQUIRED, set to `assign_user`
    - value: REQUIRED, set to user. Please keep this in line with W3ID
    - comment: NA
    - ackDuration: NA
  - Update "Add Note"
    - subject: REQUIRED, set to `add_note`
    - value: NA
    - comment: REQUIRED, set to the required note
    - ackDuration: NA

#### Alert History Options

- Usage:
  - Append to URL:PORT/ENDPOINT a `?` then options joined by `&` if multiple.
  - Query options:
    - Page: set the current page for results
      - Example: `page=5`
    - PageSize: Determines how many records are returned per page
      - Example: `pageSize=50`

#### Blackouts List Options

- Usage:
  - Append to URL:PORT/ENDPOINT a `?` then options joined by `&` if multiple.
  - Query Options:
    - location: List based on a specific location
      - Example: `location=dal13`
    - resources: List of required status'
      - Example: `resources=host1,host2,ip1`
    - events: Set if only need alerts from one environment
      - Example: `events=LINEPROTO-UPDOWN,DOCKER-DAEMON`
    - services: Set if only need alerts from one user
      - Example: `services=docker,named`

#### Blackouts Update Options

- Body: There are various configurations for update an alert see below
  - JSON object: {"blackoutUpdates": blackout}
  - Example:

```
curl -XPATCH URL:PORT/blackouts/5e8a7b29-8777-45e1-92d8-386a8651c6c7 \
-H 'Authorization: Bearer foo' \
-H 'Content-type: application/json' \
-d '{
    "blackoutUpdates": {
        "location": "dal10",
        "services": ["nomad", "consul", "vault"],
        "startTime": "2019-06-03T17:11:30.318Z",
        "endTime": "2019-06-06T17:11:30.318Z",
    },
    "comment": "Testing Update",
}'
```

#### Alert Tree Options

- Usage:
  - Append to URL:PORT/ENDPOINT a `?` then options joined by `&` if multiple.
  - `/v1/alerts/tree/nodes/alerts` expects a list of fully qualified node paths in the post data
    - for example
      - `{
        "paths": [
        "1611874690000{.dal13},1611874690000{.dal13.dar},1611874690000{.dal13.dar.01},1611874690000{.dal13.dar.01.fpc1-CMTFPC}",
        "1611874690000{.dal13},1611874690000{.dal13.dar},1611874690000{.dal13.dar.02},1611874690000{.dal13.dar.02.fpc2-CMTFPC}]",
        "1613909212000{.dal10},1613909212000{.dal10.gbl},1613909212000{.dal10.gbl.02},1613909212000{.dal10.gbl.02.KENTIK_NO_FLOW_-_TEST_ALERT}"
        ]
        }`
  - Query Options:
    - `/v1/alerts/tree/{rootNodeName}`
      - `alertLimit`: Sets number of alerts to return for each node
      - for example, `/v1/alerts/tree/1611874690000{.dal13}?&alertLimit=2` limits each node in the tree whose root node is `1611874690000{.dal13}` to 2 alerts
    - `/v1/alerts/rootNodes` and `/v1/alerts/tree/nodes/alerts`
      - `sort`: sets the sort order of the node list and follows the same format as the list summary except resource is ignored (defaults to `priority, lastReceiveTime, event, status`)
      - `rootNodes`: limits the search to only root nodes in the provided list
      - for example
        - `/v1/alerts/rootNodes?=&sort=event` would change the first sort field to event instead of priority resulting a sort order of `event, priority, lastReceiveTime, status`
        - `/v1/alerts/rootNodes?rootNodes=1611764427000{.dal13}&rootNodes=1611862568000{.dal13}` would return only the trees with root nodes 1611764427000{.dal13} or 1611862568000{.dal13} 
    - `/v1/alerts/rootNodes`, `/v1/alerts/tree/node/{nodeName}/alerts`, and `/v1/alerts/tree/nodes/alerts`
      - `pageSize` and `page`: Sets pagination options
      - for example
        - `/v1/alerts/rootNodes?=&pageSize=20&page=3` will return the third page of root nodes with 20 nodes per page
        - `/v1/alerts/tree/node/1611865678000{.dal13.sr01.2.ngcs}/alerts?=&pageSize=20&page=3` will return the third page of alerts directly assigned to only the `1611865678000{.dal13.sr01.2.ngcs}` node

### Sorting

All returned results are sorted by the API using these five fields:
- priority
- lastReceiveTime
- event
- status
- resource

Sort order can be specified by providing a sort value through a query parameter in the URL when submitting a request
to get the list of alerts. For example, `&sort=event,status`, would return a list sorted first by event and then
by status. Only the first two fields of the sort can be specified, but the returned list will be sorted by all five
fields.

The default sort order is `priority, lastReceiveTime, event, status, resource`. When handling a requested sort, the one
or two fields specified will be the first fields in the sort, followed by lastReceiveTime, then the remainder of the
fields in the default order. This provides a total of 20 sort orders.

---
### Known Bugs and Issues

 - Kapacitor uses Alerta plugin which requires us to use HTTP for creating alerts
 - OIDC Auth requires HTTP due to urlencoding

---
### Configuration
For local development configuration, scroll down to the Development Config section.

#### Environment Variables

- These are defined in the golerta.tmpl file
- Configuration found in `Jobfile.nomad.hcl.m4`

#### Ports

- 5608 - HTTP/HTTPS
- 5609 - GRPC

#### Vault

| Vault Path | Field | Value | Secret Length | Secret Dictionary |
| --- | --- | --- | --- | --- |
| secret/job/alerts-api/production | signing-key | (random) | 16 | letters, digits |
| secret/job/alerts-api/production | token | [Token Generation](#token-generation) | - | JWT Token |
| secret/job/alerts-api/production | postgres_user | alerts-api user for postgres SB | - | - |
| secret/job/alerts-api/production | postgres_pass | password for said user | - | - |
| secret/job/alerts-api/production | githubAccessToken | Personal Access Token generated via GitHub Service Acct | - | - |

#### CICD

- [Build alerts-api](https://cicd.oculus.softlayer.local/job/nettools/job/0-oculus/job/Build%20alerts-api/)
- [Deploy alerts-api](https://cicd.oculus.softlayer.local/job/nettools/job/0-oculus/job/Deploy%20alerts-api/)

#### Token Generation

- HTTP/HTTPS

Applications needing to access the Alerts API for any reason are required to hand the API a token. In order to do so they either need to have one created via SSO-Proxy (DEX) or manually generated from the Alerts API. To do so, access the alerts-api container that is running and run the following:

```
./golerta createAgentToken Bearer --config=golerta.toml
```

Add this token to the Vault Secret for either that application or update the one for this app. This completely depends on use case. For direction on the path to take please reach out the Oculus Dev team or Team Lead.


- GRPC

Applications needing to access the Alerts API via GRPC will need to have an Oculus Token generated for them. To create the token:

1. Using the below JSON blob, follow the documentation here: https://github.ibm.com/nettools/go-oculus#api-token-creation

```
{
   "aud": ["oculus.alerts.api"],
   "iss": "https://oculus.softlayer.local",
   "email": "{{EMAIL FOR APPLICATION/USER}}",
   "perm": "{{PERMISSION LEVEL FOR APPLICATION/USER}}"
}
```

- Permission Levels: admin, write, read

#### Debugging Endpoint

Debugging with pprof is now embedded and available at `/debug/pprof/*`. To utilize:

1. Get the token from vault secret `secret/job/alerts-api/{production|self-monitoring}`
2. Run the following to get a couple snapshots (the endpoint is served via the http port):

```
curl -H 'Authorization: Bearer ${TOKEN}' -k https://${URL}:5608/debug/pprof/heap > heap.0.pprof
sleep 30 curl -H 'Authorization: Bearer ${TOKEN}' -k https://${URL}:5608/debug/pprof/heap > heap.1.pprof
```

3. Use GO TOOL to view the snapshots

```
# Show top 30 resource consumers
go tool pprof -top 30 heap.0.pprof

# List code resource uses for an about process (GetAlerts for example)
go tool pprof -list GetAlerts heap.0.pprof
```

- Good read - [SRE: Debugging: Simple Memory Leaks in Go](https://medium.com/dm03514-tech-blog/sre-debugging-simple-memory-leaks-in-go-e0a9e6d63d4d)

---
#### Development Config
### Notes
The login username and password for `dex` is found in `devenv/config-dev.yaml`. You can adjust the full name of account -- displayed in UI -- by editing `username` at the bottom of file. 

In `docker-compose.yml` comment out all of the GitHub environment bars and the help_type.

### TLS/SSL

`ssl.conf` contains the configuration required. When prompted for information, just hit enter unless you need to change the defaults.

```
cd devenv
```

```
openssl genrsa -out server.key 4096
```

``` 
openssl req -new -sha256 \
    -out server.csr \
    -key server.key \
    -config ssl.conf 
```
    
``` 
openssl x509 -req \
    -sha256 \
    -days 3650 \
    -in server.csr \
    -signkey server.key \
    -out server.crt \
    -extensions req_ext \
    -extfile ssl.conf
```

On Linux you may need to change the permissions on a few files like the following,
``` 
chmod 775 server.csr; 
chmod 775 server.crt;
chmod 775 server.key;
```

Use `docker-compose-ssl.yml` instead:

```
docker-compose -f docker-compose-ssl.yml up -d
```


Good inspiration: https://gist.github.com/croxton/ebfb5f3ac143cd86542788f972434c96

Add to your system certificate store (macs: system not login)
In chrome, you may need to: `chrome://flags/#allow-insecure-localhost` and enable.

Edit `secrets.env`:
 - Verify correct username and password from the `HTTPS` option

Example secrets.env file

```
GITHUB_ACCESS_TOKEN=your-token
```

if you see the error 

```
alerts-api_1    | 2019/11/14 18:36:15 failed to initialize help configuration: GITHUB documentation REQUIRED configuration incomplete. Please provide necessary configuration
```

You will need to add the secrets.env file mentioned above with valid github credentials. 

### Start the containers up with docker-compose

Start up the docker-compose environment with `docker-compose up -d`. Verify all four containers are running with `docker-compose ps`. For logging information, review `docker-compose logs`

---
### Development Testing

#### Go Tests
Run with the test config.

    go run golerta.go server --config golerta-test.toml

Log in using credentials from the [forumsys test ldap server](http://www.forumsys.com/en/tutorials/integration-how-to/ldap/online-ldap-test-server/)

    username: gauss
    password: password

Run all unit tests:

    go test ./app/...

#### Docker Compose

Usage of Docker Compose will bring up the required applications to test a UI against:

- RethinkDB
- User Service
- Postgres
- PgAdmin4
- Dex
- Envoy
- Alerts-API

```
docker-compose up -d
docker-compose ps
```

There is a default dataset that gets loaded from json files. You can find them in the database_script folder. `history.json` , `alerts.json` and `roles.json`

If you get errors building go modules you need to pass in your user token to docker compose. You can do this one of two ways.
On mac you can start docker with the argument  ``` GIT_AUTH_USER=yourtoken docker-compose up -d ```

Or you can place your user name and token in the `docker-compose.yml` file under alerts-api change args to

```
        args:
            GIT_AUTH_USER: YOUR-GITHUB-USER
            GIT_AUTH_TOKEN: YOUR-TOKEN
```

or you can put your token in the GIT_AUTH_USER variable and that will also work

```
       args:
            GIT_AUTH_USER: YOUR-GITHUB-TOKEN
```

And you can then start up compose with just `docker-compose up -d`

**A known issue**: Alerts-API may fail on first docker-compose up. This is possibly due to timing as it requires the database to be up and running. If you find this to be, run the following:

```
docker-compose up -d --build --no-deps golerta
```

Interact with Alerts-API using `http://localhost:10000 + endpoint`. This will send traffic and requests through envoy which is required for GRPC.

### VSCode Remote Development

Configuration files exist to develop and debug the alerts-api from within a container. To develop from within a container you need to have VSCode and the remote development extension installed. Read more about it here https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.vscode-remote-extensionpack . 

You will need to uncomment one line in the `docker-compose.yml` file in order to activate it. Just remove the `#` to uncomment.

next line under build subsection
`#target: developer # Uncomment this line to use vscode remote development plugin and rebuild the alerts-api with docker-compose build alerts-api `

Be sure to rebuild the alerts api container before using it. `docker-compose build alerts-api`

VSCode should alert you to open the alerts-api from within the container. you can also type `f1` and start typing `remote development` and see options for the extension.

If you need a certain extention in vscode while running it within the container you can add it to the `extensions` section of the file `.devcontainer/devcontainer.json`

To start debugging once vscode is connected to the container you can click the play button in the left hand side. Make sure Debug is selected in the run config and click the other play button on the top left.

You can use the drop down to pick the unit test run config. It currently only supports one unit test at a time so you will need to manually type the test you want to run in it by clicking the cog button and editing the args in the following section of the `launch.json`.
```
{
        "name": "run_specific_test",
        "type": "go",
        "request": "launch",
        "mode": "test",
        "program": "${workspaceRoot}/app/db/postgres/",//Change to your package directory
        "env": {},
        "args": ["-test.v",
            "-test.run",
            "TestGetHistoryInRangeByEventReturnsDatabaseError"] // put specific test here
    },
```

 Feel free to reach out to teammembers if you need help. 

## API testing within VSCode Remote Development Environment

in the devenv folder you will find a file called **endpointtest.http**. Using the REST Client Extension by Huachao (Automatically installed in the development container) you can test the endpoint by just clicking **send request** above the endpoint. Be sure to add your token to the top of the file where it says `@token = `. 

#### alerts.key_pub.jwk and devenv

The docker-compose file requires a directory named `devenv` with some files need to run the api. Reach out to team members
on how to get copies of such files.


### Build Protobuff files.

The alerts-api container now has the tools to compile protobuff files. after starting docker-compose find the container id of the alerts api,

`docker ps -a`

Look for the `alerts-api_alerts-api ` container id.

exec into it with `docker execute -it <alerts-api_alerts-api id> /bin/bash`

cd into the proto directory,

`cd app/proto`

Now you can run make to rebuild the proto files,

`make`


#### Test Alert

- HTTP/HTTPS

```
curl -XPOST http://localhost:/v1/alerts \
-H 'Authorization: Bearer foo' \
-H 'Content-type: application/json' \
-d '{
      "attributes": {
        "region": "EU"
      },
      "correlate": [
        "1613909212000{.dal10.gb}",
        "1613909212000{.dal10}"
      ],
      "environment": "Production",
      "event": "HttpServerError",
      "group": "Web",
      "origin": "curl",
      "resource": "web01",
      "service": [
        "example.com"
      ],
      "priority": 5,
      "tags": [
        "dc1"
      ],
      "text": "Site is down.",
      "eventType": "exceptionAlert",
      "value": "Bad Gateway (501)",
      "rawData": {
        "series": [
            {
                "columns": [
                    "time" ,
                    "emitted"
                ] ,
                "name": "stats" ,
                "tags": {
                    "host": "influxwdc0401.oculus.softlayer.local" ,
                    "hostname": "influxwdc0401"
                },
                "values": [
                    [
                        "2019-03-25T23:00:00Z" ,
                        148
                    ]
                ]
            }
        ]
    }
    }'
```

- GRPC

```
{
  "newAlert": {
      "attributes": {
        "region": "EU"
      },
      "correlate": [
        "1613909212000{.dal10.gb}",
        "1613909212000{.dal10}"
      ],
      "environment": "Production",
      "event": "HttpServerError",
      "group": "Web",
      "origin": "curl",
      "resource": "web01",
      "service": [
        "example.com"
      ],
      "priority": 5,
      "tags": [
        "dc1"
      ],
      "text": "Site is down.",
      "eventType": "exceptionAlert",
      "value": "Bad Gateway (501)"
  }
}
```

#### Test Blackout

```
curl -XPOST http://localhost:10000/v1/blackouts \
-H 'Authorization: Bearer foo' \
-H 'Content-type: application/json' \
-d '{
    "location": "ams03",
    "comment": "Testing",
    "createdBy": "Paul",
    "startTime": "2019-06-07T17:11:30.318Z",
    "endTime": "2019-06-09T17:11:30.318Z",
}'
```

## Postgres and Postgres Data One time set up

Test data is needed to get the alerts-api up and running.

Place a postgres database backup tar file in `./devenv/postgresdata/`. [Get one here](https://ibm.box.com/s/nbsct6cet14p8mt14hv9z566somabeky)
That data was generated by taking all the open alerts and their history records from a production backup.

Name it **golerta.tar**

To restore the backup, start your services with 

`docker-compose up -d`

Go to PgAdmin in your browser `localhost:8091`

Username: user@example.com


Password: password123


Right click servers, click Create new server

Name: Alerts-Api

click connection tab,

Host: **postgres**
Port: **5432**

Username: **postgres**
Password: **password123**

Open Alerts-Api

Right click databases -> create database -> name is **golerta**

Hit save.

Right click golerta -> click restore

Filename: **./golerta.tar** 

Click restore

Alerts Api now has test data. Reach out to a team member if any of the step didn't work. 

### PGAdmin
Docker Compose will start PGAdmin which is a UI for interacting with the postgres DB directly.
You can access it by navigating to http://localhost:8091 in your favorite browser. The username and password 
to login, which are also in the compose file, are "user@example.com" and "password123"

From there, expand to the golerta DB to see the schema and data. To execute queries directly, choose the 
Tools | Query Tools option after golerta is open.

#### Importing data
To restore a copy of the database, place the backup file in a mounted directory and enter the running container.

`docker-compose exec pgadmin4 /bin/ash`

Copy the file to the directory of the user in the UI, which is user@example.com. Depending on the size of the backup,
this could take a while.

`cp golerta.backup /var/lib/pgadmin/storage/user_example.com`

Right click on the database in the UI, choose `restore...`, and pick the file copied over above. In the options,
disable owner and permissions and check data only.

## If you have permission issues with git 

it's because pgadmin needs root to start up. fix it with `sudo chown -R $USER:$USER devenv`

