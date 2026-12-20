# Amazon Bedrock addendum

## Verified project model: Kimi K3.1 Pro — Highspeed

The live integration uses `us.moonshotai.kimi-k3.1` through boto3 Converse in `us-east-2`, with IAM/SigV4 credentials. The account successfully completed inference with this profile; GPT-5.4 remained denied for the account. This is account-specific evidence, not a general AWS availability claim.

The [official Kimi model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-moonshot-ai-kimi-k3-1-highspeed.html) identifies the base ID `moonshotai.kimi-k3.1` as Kimi K3.1 Pro — Highspeed. It documents **maximum reasoning by default**, which is retained in these experiments. The optional low-cost reasoning-off experiment was not pursued after the user requested preserving reasoning.

Standard US rates used for estimates are $4.40/M uncached input, $22/M output, $0.22/M cache reads, and $5.50/M cache writes. Automatic cache activity must be included even when the caller did not explicitly request caching. The tested `CountTokens` operation is unsupported for this model. The pipeline guards new development runs using conservative input-byte reservations and records actual usage, including cache tokens and truncated responses. It permits finite runs without a dollar cap after validation, while retaining explicit call/token budgets and all artifacts.

See `ismayil/README.md` for the IAM Converse command, cost controls, source-context selection, and isolated evaluation helper. Earlier OpenAI-provider options below remain available, subject to account access.

## Exact GPT-5.2 availability

The [current official AWS OpenAI model catalog](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards-openai.html) does **not** list GPT-5.2. It lists newer first-party OpenAI models, including GPT-5.4, as well as the separate open-weight GPT-OSS models. Therefore an Amazon Bedrock API key should not be sent to OpenAI's public endpoint, and `gpt-5.2` should not be assumed to be a valid Bedrock model ID. GPT-OSS-120B is not GPT-5.2.

If the project specifically requires GPT-5.2, use a separate OpenAI API key with the direct OpenAI provider. If the goal is satisfying the instructor's request for a stronger modern model using the existing Bedrock account, the documented GPT-5.4 or Claude Sonnet 4.6 are concrete alternatives. No account entitlement or inference call was checked in this research.

## Recommended Bedrock options verified against official model cards

| Model | Runtime model/profile ID for US cross-Region inference | Verified API support | Notes |
|---|---|---|---|
| [OpenAI GPT-5.4](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-54.html) | `us.openai.gpt-5.4` | Responses, Chat Completions, Converse | Not InvokeModel. Runtime requires a system inference profile rather than `openai.gpt-5.4`. `us-east-1` supports US cross-Region inference. |
| [Claude Sonnet 4.6](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-6.html) | `us.anthropic.claude-sonnet-4-6` | Converse, InvokeModel | Model is Active in retrieved card. Underlying model ID is `anthropic.claude-sonnet-4-6`; use profile for US on-demand cross-Region inference. |
| [Claude Opus 4.6](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-opus-4-6.html) | `us.anthropic.claude-opus-4-6-v1` | Converse, InvokeModel | Underlying model ID `anthropic.claude-opus-4-6-v1`; use profile for US cross-Region inference. |
| [Claude Sonnet 4.5](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-5.html) | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | Converse, InvokeModel | Dated model ID is reproducible but retrieved card says Legacy, EOL April 8, 2027 (GovCloud differs). Prefer Active 4.6 for fresh setup. |

Availability and permission depend on AWS region and IAM identity. Cross-Region inference can send data to other AWS regions in the named geography. Profiles are concrete AWS IDs but are not equivalent to OpenAI's dated snapshot guarantees. Log the exact requested profile, response metadata/request ID, date, and settings.

## Authentication

Official [Use an Amazon Bedrock API key](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html) documents:

- Environment variable: `AWS_BEARER_TOKEN_BEDROCK`.
- HTTP header: `Authorization: Bearer <Bedrock API key>`.
- API keys inherit or receive IAM permissions; possession of a key alone does not guarantee access to a model/profile.

Official [API keys](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html) says short-term keys last up to 12 hours or the session duration. Do not paste credentials into chat or commit them. Configure them through the environment's secrets/settings or an interactive local terminal prompt.

## GPT-5.4 through the existing Responses-style transport

The [official Responses guide](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-responses-api.html) recommends the runtime endpoint when the model/API supports it:

- Base URL: `https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1`
- POST path: `/openai/v1/responses`
- JSON model: `us.openai.gpt-5.4`
- Authorization: Bedrock bearer token.

Example request body (no credential):

```json
{
  "model": "us.openai.gpt-5.4",
  "input": [{"role": "user", "content": "Return one Python pytest test for a pure addition function."}],
  "max_output_tokens": 1024,
  "store": false
}
```

When using the OpenAI SDK, AWS documents setting `OPENAI_API_KEY` to the **Bedrock** key and `OPENAI_BASE_URL` to the Bedrock endpoint. For this project's custom transport, keeping a separate Bedrock key variable and explicit provider selection is clearer and prevents accidental delivery of a Bedrock key to OpenAI's public API.

Runtime Responses authorizes `bedrock:InvokeModel` on the inference profile **and the account's default project**. It does not support OpenAI-compatible `GET /models`; use the AWS control-plane model/profile discovery operations or AWS console to inspect availability. A failed GET `/openai/v1/models` is not evidence that runtime Responses is unsupported.

The Mantle alternative for GPT-5.4 uses `https://bedrock-mantle.us-east-1.api.aws/openai/v1` with model `openai.gpt-5.4`. This model's Mantle prefix is `/openai/v1`, whereas some other Mantle models use `/v1`; do not assume a single prefix for all models.

## Provider-neutral Converse transport

Official [Converse API reference](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html):

- POST `https://bedrock-runtime.<region>.amazonaws.com/model/<URL-encoded-model-or-profile-ID>/converse`.
- `system`: list of text blocks.
- `messages`: roles `user`/`assistant` with content text blocks.
- `inferenceConfig.maxTokens`: completion budget.
- Text response: `output.message.content[*].text`.
- Record `stopReason`, `usage`, `metrics`, and AWS request ID. Reject partial `max_tokens` output as an incomplete suite; do not assume HTTP 200 means a usable completed file.

A complete minimal Claude Sonnet 4.6 payload is:

```json
{
  "system": [{"text": "Return only a complete Python pytest file."}],
  "messages": [{"role": "user", "content": [{"text": "Test real application logic using the supplied source."}]}],
  "inferenceConfig": {"maxTokens": 4096}
}
```

Use `us.anthropic.claude-sonnet-4-6` as the URL model/profile segment for `us-east-1`; encode it using `urllib.parse.quote(model_id, safe="")`. Send the same Bedrock bearer authorization header. Leave provider-specific reasoning settings absent for a basic call; Sonnet4.6 card documents thinking off by default and recommends adaptive thinking when enabled. Do not forward OpenAI `reasoning` fields unchanged to Claude.

## Practical project recommendation

Implement explicit `bedrock` provider selection using the documented Converse schema for multi-vendor support, or a distinct Bedrock Responses provider if retaining the current OpenAI-shaped requests. Default to one confirmed model/profile first, run a very small paid connectivity/pilot request after secret configuration, and then compare two predeclared models on the same cases and budgets. Keep GPT-5.2 direct-OpenAI support available, but do not silently substitute another model under the GPT-5.2 label.

## Implementation clarification for GPT-5.4 Responses

The runtime section of the [AWS Responses guide](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-responses-api.html#bedrock-mantle-responses-runtime) explicitly states that the request and response format is the same on runtime and Mantle. It lists the differences rather than introducing a new response envelope. Thus the existing OpenAI parser for top-level `status`, `output` message items, `output_text` content parts, and `usage` is appropriate according to documentation; this still requires a live smoke test before claiming interoperability.

AWS delegates detailed schema documentation to the [OpenAI Responses create reference](https://developers.openai.com/api/reference/resources/responses/methods/create), which explicitly allows input roles `user`, `assistant`, `system`, and `developer`. It documents `max_output_tokens` minimum 16, including reasoning tokens. No distinct AWS minimum or system-role prohibition appears in the fetched AWS guide. `store:false` is explicitly supported in AWS's retention section, including runtime; it does not need to be omitted.

The [AWS API key reference](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-reference.html) states short-term keys can be used **only in the region from which they were generated**. Ask for the AWS region or require configuration; do not assume `us-east-1` for an existing key. The fetched reference does not establish the same blanket region restriction for all long-term keys.

A credential-free curl template derived from the official AWS runtime HTTP example and GPT-5.4 model card is:

```sh
curl --fail-with-body "https://bedrock-runtime.${AWS_REGION}.amazonaws.com/openai/v1/responses" \
  -H "Authorization: Bearer ${AWS_BEARER_TOKEN_BEDROCK}" \
  -H "Content-Type: application/json" \
  -d '{"model":"us.openai.gpt-5.4","input":[{"role":"system","content":"Return only Python code."},{"role":"user","content":"Write one pytest test for addition."}],"max_output_tokens":1024,"store":false}'
```

The `us.` profile requires a region where that profile is supported. In regions outside the documented US geography, inspect the model card before choosing a different profile; do not silently switch to global routing. `curl --fail-with-body` is useful to the human for setup diagnostics, but application logging should avoid exposing credentials or blindly persisting potentially sensitive response headers.
