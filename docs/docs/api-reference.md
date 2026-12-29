# API Reference

The PromptHub API is a REST API generated from FastAPI. The live interactive documentation is available at:

- **Swagger UI:** `http://localhost:8000/api/docs`
- **ReDoc:** `http://localhost:8000/api/redoc`
- **OpenAPI JSON:** `http://localhost:8000/api/openapi.json`

All endpoints are under `/api/v1`. Authentication is required for all endpoints. Use a Bearer JWT obtained from `/api/v1/auth/login`.

---

## Authentication

### POST /api/v1/auth/register
Create a new user account. Every new account is a consumer. Passwords need at least 8 characters.

**Body:**
```json
{
  "username": "string",
  "email": "user@example.com",
  "password": "string",
  "full_name": "string"
}
```

### POST /api/v1/auth/login
Obtain a JWT token.

**Body:**
```json
{ "username": "string", "password": "string" }
```

**Response:**
```json
{ "access_token": "string", "token_type": "bearer" }
```

### POST /api/v1/auth/forgot-password
Create a short-lived password reset token for an email address. The response does not contain the token unless `EXPOSE_RESET_TOKEN` is on, which is for local demos only.

**Body:**
```json
{ "email": "user@example.com" }
```

### POST /api/v1/auth/reset-password
Reset a password with a valid reset token.

**Body:**
```json
{ "token": "string", "new_password": "new secure password" }
```

A reset ends every older session and reset token for that person.

---

## Users

These endpoints need the admin role.

### GET /api/v1/users
List the accounts and their roles.

### PATCH /api/v1/users/{user_id}/roles
Set the roles of an account. The last administrator cannot be removed.

**Body:**
```json
{ "roles": ["author", "reviewer"] }
```

### POST /api/v1/users/{user_id}/password-reset
Create a reset token to give to the user privately.

---

## Prompts

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET | /prompts | List/filter library | Consumer |
| POST | /prompts | Create prompt | Author |
| GET | /prompts/{id} | Prompt detail (increments view count) | Consumer |
| PATCH | /prompts/{id} | Update metadata (Draft only) | Author (owner) |
| GET | /prompts/{id}/versions | Version history | Consumer |
| POST | /prompts/{id}/versions | Create new version | Author |

**Query filters for GET /prompts:**
- `category` — exact match
- `status` — exact match
- `owner_id` — UUID
- `tag` — checks if tag is in the JSONB array
- `risk_level` — Low / Medium / High

---

## Versions

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET | /versions/{id}/diff/{other_id} | Side-by-side diff | Consumer |
| POST | /versions/{id}/transition | Workflow transition | Per state |

`POST /prompts/{id}/versions` accepts an optional `variables` list, so you can save a version and its variables together. The list must match the `{{names}}` in the prompt text.

Once a version is Approved, Production, or Retired, requests to add test cases, record test results, record governance checks, or change its variables return 400. Promoting a run to a test case still works, so that good results carry forward to the next version.

**Transition body:**
```json
{ "to_status": "In Review", "comment": "Optional reason" }
```

Valid transitions and role requirements:

| From | To | Roles |
|------|-----|-------|
| Draft | In Review | Author, Reviewer, Approver |
| In Review | Testing | Reviewer, Approver |
| In Review | Draft | Reviewer, Approver |
| Testing | Approved | Reviewer, Approver |
| Testing | In Review | Reviewer, Approver |
| Approved | Production | Approver only |
| Approved | Testing | Approver only |
| Production | Retired | Approver only |

Moving a version from Testing to Approved requires all five governance checks (PII, Compliance, Bias, Hallucination, and Ownership) to be recorded. It also checks the mean evaluation score:

- **Meets the pass mark** (85%, or 90% for High risk): the version is approved.
- **Low risk, 70% to below 85%:** an Approver must give a reason in `comment`. Otherwise, the request returns 400.
- **Medium or High risk, 70% to below the pass mark:** the request returns 400.
- **Below 70%:** the request returns 200, but the version goes back to Draft. Check `status` in the response.

---

## Evaluations

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| POST | /versions/{id}/evaluations | Record evaluation run | Reviewer |
| GET | /versions/{id}/evaluations | List evaluations | Consumer |

**Evaluation body:**
```json
{
  "accuracy_score": 9,
  "completeness_score": 8,
  "tone_score": 10,
  "hallucination_score": 8,
  "formatting_score": 9
}
```

All scores must be 1–10. The overall score is computed server-side using the weighted formula:
`(accuracy × 0.30 + completeness × 0.25 + tone × 0.15 + hallucination × 0.20 + formatting × 0.10) × 10`

---

## Test Cases

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| POST | /versions/{id}/tests | Add test case | Reviewer |
| GET | /versions/{id}/tests | List test cases | Consumer |
| PATCH | /tests/{id} | Record result (Pass/Fail) | Reviewer |

---

## Governance Checks

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| POST | /versions/{id}/governance-checks | Record check | Reviewer |
| GET | /versions/{id}/governance-checks | List checks | Consumer |

**Valid check_type values:** `PII`, `Compliance`, `Bias`, `Hallucination`, `Ownership`

**Valid result values:** `Pass`, `Flag`, `Fail`

---

## Dashboard

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET | /dashboard/metrics | All dashboard metrics | Consumer |

---

## Workflow Runner and v2 Workspace

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET/POST | /versions/{id}/variables | Read or define template variables | Author |
| GET/POST | /versions/{id}/examples | Read or create good input/output examples | Author |
| POST | /versions/{id}/run | Execute through the server-side model gateway and persist the run | Consumer for Approved/Production |
| GET | /runs | Run history; Consumers see own runs, Reviewers can see all | Consumer |
| POST | /runs/{id}/rating | Submit structured output feedback on your own run; Reviewers and Approvers can rate any run | Consumer |
| GET | /versions/{id}/field-quality | Aggregate real-usage quality signal | Consumer |
| POST | /runs/{id}/promote-example | Promote a run to an example; Authors can promote only their own runs | Author |
| POST | /runs/{id}/promote-test | Promote a run to a test case | Reviewer |
| POST | /runs/{id}/publish | Publish a run, or post it as a comment on a GitHub pull request; Authors can publish only their own runs | Author |
| POST | /integrations/{source}/fetch | Pull read-only source content into a run input | Consumer |
| GET/POST | /comments | Read or post workflow/version/run comments; run comments are limited to the run's owner, Reviewers, and Approvers | Consumer |

The run endpoint enforces role/status access, required variables, governance checks, approved model routing, persistence, and blocked-attempt logging. The browser never receives model credentials.

---

## Style Profiles

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET | /style-profiles | List governed style profiles | Consumer |
| POST | /style-profiles | Create a style profile and rules | Author |
| POST | /prompts/{id}/style-profile/{profile_id} | Attach a profile to a workflow | Author |
| POST | /style-check | Flag banned phrases and terminology in output | Consumer |

---

## Deployment Webhooks

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET/POST | /webhooks | List or create deployment webhook endpoints | Approver |
| PATCH | /webhooks/{id} | Update endpoint metadata, URL, secret, or active state | Approver |
| GET | /webhooks/deliveries | Inspect recent webhook delivery attempts | Approver |
| POST | /webhooks/deliveries/{id}/retry | Retry one failed or pending delivery | Approver |
| POST | /webhooks/retry-pending | Retry all due pending deliveries | Approver |

When a version transitions from Approved to Production, PromptHub emits `prompt.production_deployed` to each active endpoint. Payloads include prompt metadata, the production version, rendered template text, previous production version metadata, and a unified diff. Requests include `X-PromptHub-Signature-256: sha256=<hmac>` using the endpoint secret.

---

## Audit

| Method | Path | Description | Min role |
|--------|------|-------------|----------|
| GET | /audit/export | Download audit log as CSV | Approver |

---

## Error responses

All errors follow FastAPI's default format:

```json
{ "detail": "string or object" }
```

Common status codes:

| Code | Meaning |
|------|---------|
| 400 | Bad request (validation, business rule violation) |
| 401 | Unauthenticated (missing or invalid token) |
| 403 | Forbidden (insufficient role, or separation-of-duties violation) |
| 404 | Resource not found |
| 422 | Unprocessable entity (Pydantic validation error) |
