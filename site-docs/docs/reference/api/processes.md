# Processes

Linear Citizens and Polis process drafts, future-step ordering, explicit activation and completion. Organizer routes.

10 operations. Generated; do not edit.

### `POST` `/api/v1/processes`

**Create Process**

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `assembly` | AssemblyCreate | yes |  |
| `steps` | array of ProcessStepIn | yes | Steps |
| `participants` | array of ParticipantIn | no | Participants |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: ProcessCreated |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `GET` `/api/v1/processes/templates`

**List Templates**

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: any |

### `GET` `/api/v1/processes/{assembly_id}`

**Get Process**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `PUT` `/api/v1/processes/{assembly_id}`

**Update Process**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |
| `name` | string or null | no | Name |
| `description` | string or null | no | Description |
| `language` | string (`en`, `it`, `de`, `fr`, `es`) or null | no | Language |
| `scheduled_at` | string (date-time) or null | no | Scheduled At |
| `recording_mode` | string (`orchestrated`, `independent`, `plenary`) or null | no | Recording Mode |
| `expected_participants` | integer or null | no | Expected Participants |
| `default_table_count` | integer or null | no | Default Table Count |
| `analysis_instructions` | string or null | no | Analysis Instructions |
| `auto_purge_device_audio` | boolean or null | no | Auto Purge Device Audio |
| `redact_names` | string or null | no | Redact Names |
| `audio_retention_days` | integer or null | no | Audio Retention Days |
| `participant_consent` | string (`required`, `optional`) or null | no | Participant Consent |
| `zero_retention` | boolean or null | no | Zero Retention |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `POST` `/api/v1/processes/{assembly_id}/steps`

**Add Step**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |
| `step` | ProcessStepIn | yes |  |
| `position` | integer or null | no | Position |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 201 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `PUT` `/api/v1/processes/{assembly_id}/steps/order`

**Reorder Steps**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |
| `ids` | array of string | yes | Ids |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `DELETE` `/api/v1/processes/{assembly_id}/steps/{step_id}`

**Remove Step**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |
| `step_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `PUT` `/api/v1/processes/{assembly_id}/steps/{step_id}`

**Update Step**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |
| `step_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |
| `title` | string or null | no | Title |
| `configuration` | object or null | no | Configuration |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `POST` `/api/v1/processes/{assembly_id}/steps/{step_id}/activate`

**Activate Step**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |
| `step_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |

### `POST` `/api/v1/processes/{assembly_id}/steps/{step_id}/complete`

**Complete Step**

**Parameters**

| Name | In | Type | Required | Description |
|---|---|---|---|---|
| `assembly_id` | path | string | yes |  |
| `step_id` | path | string | yes |  |

**Request body** (`application/json`, required)

| Field | Type | Required | Description |
|---|---|---|---|
| `expected_revision` | integer | yes | Expected Revision |

**Responses**

| Code | Meaning | Body |
|---|---|---|
| 200 | Successful Response | `application/json`: ProcessDetail |
| 422 | Validation Error | `application/json`: HTTPValidationError |
