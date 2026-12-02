<!--
SPDX-FileCopyrightText: 2026 AOT Technologies

SPDX-License-Identifier: Apache-2.0
-->

# Privacy policy and compliance

The Node Wire project is committed to ensuring privacy and secure data handling out-of-the-box. As a framework facilitating the orchestration of integrations between Large Language Models (LLMs) and various enterprise/healthcare systems, Node Wire adheres to strict principles to prevent inadvertent data exposure.

## Core privacy principles

1. **No Phone Home:**
   Node Wire does not send usage data, telemetry, or analytics to AOT Technologies or any vendor endpoint. It does emit OpenTelemetry signals to an endpoint *you* control: the REST/gRPC entrypoint calls `init_observability()` at startup, which installs OTLP trace, log, and metric exporters (default: a local collector, overridable with the standard `OTEL_EXPORTER_OTLP_*` variables). Exports are sanitized, and they only leave the process when a collector is reachable.

2. **No Data Persistence by Default:**
   Node Wire acts as an orchestration and routing layer. It does not contain a built-in database for persistent storage of transaction data, logs, or payloads. Any data persistence must be explicitly configured by the user via connectors (for example, storing a file in Google Drive). The local [playground](#playground) is the exception; it is a checkout-only developer tool.

3. **Zero PII/PHI in Source Control:**
   The repository is routinely audited to ensure no Personally Identifiable Information (PII) or Protected Health Information (PHI) is committed to source control.

## Testing and placeholder data

All unit tests, end-to-end tests, and sample circuits in the `tests/` and `playground/` directories strictly use fabricated placeholder data.

- **Placeholder emails:** `doc@example.com`, `patient@example.com`, `noreply@node-wire.local`
- **Placeholder patient IDs:** `12724066`, `eXYZ123`
- **Placeholder credentials:** Credentials in tests use explicit `dummy`, `test`, or `mock` markers (for example, `sk_test_mock`).

If you are contributing to Node Wire, you **must** ensure that no real data from your environment is included in your commits.

## Playground

The [playground](https://github.com/AOT-Technologies/node-wire/blob/main/playground/README.md) is a local developer tool for a checkout. It is not in any wheel or image.
What it stores and sends:

- **SQLite state.** Circuits, runs and their step inputs and outputs, chats with their messages and
  tool calls, model connections and build jobs are stored in `playground/.data/playground.db`, with
  build files in `playground/.data/jobs/<id>/` (or under `NW_PLAYGROUND_DATA_DIR`). Nothing secret is
  stored there: secret inputs are masked. Step outputs and chat tool results can still hold
  whatever the connector returned, so delete the folder when you are done with real data.
- **Tenant secrets** go to node-wire's own secret store. When none is configured, `nw playground`
  uses the runtime's encrypted local secret file in `~/.node-wire/playground`.
- **AI model provider API keys** that you enter in AI models are encrypted (Fernet) before they are
  stored in the playground database. The encryption key is a separate file, `chat-keys.key`, in
  `~/.node-wire/playground`, outside the repository. The API never returns a saved key.
- **Chat** sends your prompts, attachments and the connectors' tool results to the model provider
  you pick (Groq, OpenAI, Anthropic, NVIDIA, OpenRouter or a local Ollama).
- **Circuit LLM steps** run on the model picked in the step: Claude Code with your own Claude login
  (the input text goes to Anthropic) or a provider from AI models (it goes to that provider).
- **Build with AI** runs Claude Code, with your own Claude login or an Anthropic provider's API
  key from AI models. The resources and notes you give it are sent to Anthropic.

Do not send PHI or other confidential data to a provider unless your agreement with it allows that.

## Logging

By default, Node Wire logging is configured to provide operational visibility without exposing sensitive payloads. However, when running the MCP Server or REST API in `DEBUG` mode, certain raw HTTP requests and responses may be logged for troubleshooting.

**Guidance:** Do not run Node Wire in `DEBUG` logging mode in production environments to prevent the accidental leakage of sensitive data into system logs.

## Security disclosures

If you discover a potential privacy or security vulnerability within Node Wire, do not disclose it publicly. Refer to our [Security policy](https://github.com/AOT-Technologies/node-wire/blob/main/SECURITY.md) for instructions on how to securely report issues to the maintainers.

## Related docs

- [HIPAA considerations](compliance/hipaa-considerations.md) — deployment guidance for PHI workloads
- [Configuration](configuration.md) — log redaction and other security settings
