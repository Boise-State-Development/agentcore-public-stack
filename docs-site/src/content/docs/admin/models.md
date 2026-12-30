---
title: Models
description: Configure the models offered to users.
sidebar:
  order: 5
---

:::caution[Draft]
This page is a scaffolded placeholder — content to be written.
:::

AI Configuration group. Manage the model catalog (Bedrock, Gemini, OpenAI); backed by the `/admin/manage-models` pages.

## Output limit (Max Output Tokens)

Each model has two output numbers, both on its edit page under **Admin → Models**:

- **Max Output Tokens** (Model capabilities) is the most the model can write in one call. It comes from the model card and is a ceiling, not what is sent.
- The **Max Output Tokens** row under **Inference parameters** holds the **Default** the runtime sends on every call. Agent authors cannot change it: the Agent Designer hides `max_tokens` on purpose, so this default governs every agent and every chat on that model.

When a response reaches the default, it stops there and the chat says it was cut off at the model's output limit. **Continue** sends a follow-up turn and the model carries on from where it stopped. On Claude 4.6 and later models, which do not accept an assistant prefill, the continuation is a new model call: it can restart a sentence or repeat a table header at the join.

A higher default does not make ordinary answers longer or more expensive, because a call bills only the tokens it writes. It raises the cost of the worst case. On Claude Opus 5.5 at $22 per million output tokens, a call that reaches 32,000 tokens costs about $0.70, and one that reaches 64,000 costs about $1.41.

### Raising the default on an existing model

The curated catalog sets a default when a model is first added. A model that is already in your catalog keeps the value it was saved with, so a new release does not change it. In releases after 1.33.0 the curated default for Claude Opus 5.5 is 64,000 (it was 32,000). To bring an existing row up to date:

1. Open **Admin → Models**, then the model (for example Claude Opus 5.5).
2. Expand **Inference parameters**.
3. In the **Max Output Tokens** row, set **Default** to the new value, for example `64000`. It cannot exceed the row's **Max**, which cannot exceed the model's Max Output Tokens.
4. Save. The next turn on that model uses the new default; no deploy or restart is needed.

To update every environment at once, an operator can run `backend/scripts/backfill_model_output_caps.py` instead. It changes only rows still on the old curated default and leaves any row an admin has edited alone. It is a dry run unless you pass `--apply`.

Claude Haiku 5.5 keeps a 32,000 default on purpose. A Haiku 5.5 prompt over 100,000 tokens is billed at 5x, and a long answer is re-sent as input on the next call, so a larger default can push the following call over that line.

## Task models

The **Task models** tab under **Admin → Models** chooses the model the platform uses for its own background work, separate from the models users chat with:

| Task | What it does | Built-in default |
|---|---|---|
| Conversation titles | Names each new conversation from its first message | Nova Micro |
| Tool activity summaries | Writes the one-line description of a batch of tool calls | Nova Micro |
| Conversation compaction | Summarizes the older part of a long conversation so it fits the context | Nova 2 Lite |
| Structured extraction | Pulls a skill's named fields out of documents (`document_extract`) | `DOCUMENT_EXTRACT_MODEL_ID`, set at deploy time |

For each task you pick a model and, when the model has one, an **Effort** level (Claude's `effort` setting). Leave the model on **Default** to keep the built-in choice.

- **Who can be assigned:** any enabled Bedrock model in the catalog that reads and writes text. Users don't need access to it; access grants apply only to chat.
- **When it applies:** within a minute, with no deploy. A compaction change applies from each conversation's next compaction, so existing summaries are not rewritten.
- **Fallback:** a task never fails because of this setting. If the assigned model is turned off, deleted or retired with no replacement, the task runs its default and the tab says why. A retired model with a replacement runs the replacement.
- **Cost:** every task is metered. Each model call writes a cost record priced from the model's catalog row, and it counts against the quota of the user whose conversation it ran for, so a larger model costs that user, not the platform. The calls show under their own kinds in the release ledger (`session_title`, `tool_summary`, `compaction_summary`, `document_extract`), never as chat turns. A default with no catalog row (Nova Micro and Nova 2 Lite, unless you add them) is recorded with its tokens but no cost. Add the model to the catalog to price those calls.
- **Retirement watch:** the built-in defaults are not in the curated catalog, so the tab notes when a default has no catalog row. The daily [AWS retirement check](#aws-retirement-dates) still covers those ids. Adding the model to the catalog also lets you set its replacement.

## AWS retirement dates

Once a day the platform compares the models it uses with the retirement dates Amazon Bedrock publishes. **Manage Models** then shows:

- **A badge** on the model's row: *AWS Legacy* when AWS has scheduled its end, *Ended by AWS* once requests to it fail.
- **A notice above the list** when a model needs you to act, with the date and what to do. It covers models the platform's code uses that have no row, such as the one behind knowledge base search.

A model needs action when AWS has scheduled its end and you haven't marked it deprecated, when your own retirement date is not before AWS's, when AWS's date is within 30 days, or when AWS may be raising its price. Marking a model deprecated clears the first of those right away.

The `models-needing-retirement` CloudWatch alarm sends the same signal to the platform's alarm topic. It notifies once, when the first model needs action, so check the page for others.

Below the list, the page says when the check last ran, and warns if that was more than two days ago.

The check never changes a model. The **Retires on** date you enter is only shown to people: on that day, set the status to *retired* yourself.

AWS publishes nothing for some models, and models called directly from OpenAI or Google aren't AWS's to list. The page names those, so check with the provider.
