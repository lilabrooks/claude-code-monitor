# How task classification works

The monitor records **what a task used** from the transcript. It estimates **what the user asked for** with a classifier. A policy then compares the label with the recorded model and effort. In the orchard demo, “Commit the updated orchard notes” gets the class `chore`. Its Opus/max configuration exceeds the policy ceiling, so the task enters the review queue. The recorded 62,000 tokens stay the same under the policy trial.

## From request to label

1. **Attribute the calls.** The monitor follows transcript links from a main-thread call to the human prompt that owns it. For a worker, it follows launch evidence back to the originating task. A worker can finish after the next prompt arrives. An instruction typed while Claude is working counts as a prompt from where it was delivered into the conversation, not from when it was typed; calls after delivery belong to it. Task notifications and CI events use the same record type and are not prompts. When links are missing, a call made between typing and the first record under the delivered instruction, or a worker found only through a prompt ID that the queued instruction shares, stays unattributed. Unresolved calls remain in the usage totals as unattributed.
2. **Interpret follow-ups.** A standalone request takes the `direct` route. An acceptance such as “yes” after an offer to edit a file can take the `accept` route and get a fresh label for that edit. A plain continuation can `inherit` the parent’s class and request scope, with reduced confidence. A missing proposal or a choice between actions can produce an `uncertain` route. The offer is read from the words right after the offer phrase: “want me to continue?” is a continuation, but “want me to fix the remaining tests?” proposes a new action, any alternative (“fix it or leave it”) or two different offers (“I can review alpha. I can review beta.”) is a choice, while “say the word” only invites a yes to the offer before it, and a continuation offer followed by a sign-off is treated as uncertain. Only a short closing line that reads as a sign-off (“Let me know…”, “Thanks!”) is skipped; a final instruction is not. Offers quoted in code spans are ignored. The previous prompt is the nearest linked human prompt, even one that received no calls, and context stops at a project change, compaction, interrupt or broken link. A prompt whose records carry no links takes the previous prompt by time, within the same bounds, and a preceding reply written entirely in another directory also stops the context. With a model classifier enabled, a task that was not sent (for example over `--classifier-limit`) stays pending with no verdict, and so do follow-ups that would inherit from it. Only a task whose request failed or returned no usable answer falls back to the heuristic, and its `source` says `classifier failed`.
3. **Assign class and scope.** The default heuristic weighs the opening instruction, request wording, and observed activity such as edits, file reads, and tool calls. It estimates scope from call, edit, and subagent counts. A model classifier instead assigns class and scope from request excerpts. In `tasks.json`, inspect `source`, `label_status`, `route`, `size_source`, and `inherited_from` to see how a row got its labels; `unknown` lists which of class, scope, model and effort are unknown; a model counts as unknown when it has no policy tier. A cached answer is replayed for the task that received it; another task with an identical payload reuses it only when every saved answer for that payload agrees. Saved answers that disagree, even for the same task, leave the task pending rather than letting row order decide.

| Task type | Orchard example |
|---|---|
| Analysis | Compare two irrigation windows. |
| Architecture | Design a data model for sensor readings. |
| Chore | Commit updated orchard notes. |
| Conversation | Say good morning. |
| Debugging | Diagnose a failing test for empty readings. |
| Exploration | Locate the frost threshold in the existing code. |
| Implementation | Add a weekly CSV export. |
| Research | Look up rainfall units in the weather service documentation. |

Scope can be small, medium, large, or unknown. The action and its extent are separate judgments. For example, “review the changes described in that file” can establish analysis while leaving the review’s scope unclear. A retry with no identifiable prior action can leave both fields unknown. The confidence field describes the **class**. Treat the default 0.5 review threshold as a filter; these evaluations did not calibrate it as a probability of correctness.

## What the optional model sees

The current classifier uses the `v5` input/cache version. Each item includes up to 1,200 characters of the request, keeping the beginning and end, and up to 200 characters of the preceding eligible human prompt. For requests of 40 words or fewer, it can also include the final 400 characters of the preceding eligible assistant reply. Omission markers identify excluded context. The model returns a class, scope, class confidence, and a short reason.

With `--classifier bedrock`, those excerpts go to the configured Bedrock model. With `--classifier claude-cli`, they go through the CLI’s configured provider. Requests can be batched. A project filter restricts the source records; words pasted into an eligible message can still be sensitive. The local answer cache incorporates the payload, classifier version, backend, model, effort, bare mode, and project scope. [Input construction and cache](../ccmonitor/llm_classify.py)

## From label to model-fit verdict

The policy defines model-tier and effort bounds for each class and size. A footprint-based size can relax the medium policy bound but cannot make it stricter. The comparison normally uses the full task’s main-thread model/effort pair with the largest token share. Date filters select the calls charged in the report, so a date slice can show only part of the task that produced its verdict. `config_mix` describes the whole task's main thread; `selected_config_mix` describes the selected calls, workers included with a `worker:` prefix, on one denominator. Confident rows with an unknown class form their own groups in `by_class_and_size`, and `by_class_and_size_accounting` shows the groups adding back to the confident rows.

An unknown class leaves model fit unassessed. For a known class with unknown scope, the monitor tries all three sizes and returns a verdict only if they agree. The dashboard flags qualifying over-provisioned tasks and reprices their observed usage. Whether a cheaper configuration can do the work equally well requires a separate outcome test. [Routing, task policy and verdicts](../ccmonitor/classify.py)

## How it was tested

**Offline regression tests.** Synthetic transcripts and fake backend responses exercise attribution, follow-up routing, project boundaries, cache reuse, and scope handling. Cases include the same “yes” after different offers, an unlinked worker, a one-call date window, and an invalid or missing scope. The dashboard test runs the orchard session through the CLI and checks all eight classes, the late worker’s owner, and a flagged task’s trial cost. Run the suite from the repository root:

```sh
python3 -B -m unittest
```

**Blind comparison with saved Haiku v4 answers.** One Codex reviewer labeled bounded excerpts before seeing the saved model answers. For verdict agreement, both sets of labels went through the same policy using the same task configuration. These are historical results from personal-account transcripts; the synthetic demo demonstrates how the software works but contributes no observations to these scores.

| Cohort | Scored | Class agreement | Scope agreement | Verdict agreement |
|---|---:|---:|---:|---:|
| Initial random draw of Haiku-answered tasks | 48/48 | 37/48 (77%) | 36/48 (75%) | 38/48 (79%) |
| Separate random pilot from previously unreviewed sessions | 48/48 | 32/48 (67%) | 40/48 (83%) | 37/48 (77%) |
| Targeted follow-ups, exact input matches only | 32/42 | 18/32 (56%) | 21/32 (66%) | 23/32 (72%) |

The ten unscored follow-ups had changed inputs. Only two of eight retries could be scored. Of five scorable tasks whose action was clear to the reviewer but whose scope was unknown, Haiku matched the class on four and returned unknown scope on one; none matched both. A separate check of 11 inherited rows found eight matching classes, six matching scopes, and eight matching verdicts. Those rows describe the router copying a parent’s label.

The samples have different selection rules and should be read separately. They measure agreement with one reviewer on the available excerpts. Performance of the current v5 input path, the revised candidate prompt, and Sonnet on Bedrock remains unmeasured in these comparisons. The [paired comparison protocol](../experiments/classifier-comparison/README.md) describes how to hold inputs and policy fixed for a future test. Historical transcripts and reviewer handoffs stay outside the repository.
