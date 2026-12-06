# Paired classifier comparison

The three arms are v4 Haiku, candidate Haiku, and candidate Sonnet. The first pair measures the effect of changing the system prompt. The second measures the effect of changing the model. The production classifier still uses its own system prompt. The experiment scripts use local files and never invoke a provider.

The historical packets contain private transcript excerpts and live outside the checkout. For the commands below, set `EVAL_DIR` to your private packet directory and `V4_CACHE` to your archived v4 cache file. The public [classifier guide](../../docs/classifier.md) includes aggregate results.

## Reviewer guidance for future labeling rounds

Include these scope notes in new blind reviewer packets before labeling begins. Use only the excerpt the classifier would see.

- **What work does each check require?** Several checks against one piece of evidence can still form a focused, medium review. A single report can warrant large scope when its conclusions require substantial, separate investigations. A checklist or a required results table tells you what to cover. Its row count alone tells you little about the work.
- **Would the reference change the scope?** For a follow-up such as “fix that,” read the preceding exchange for what “that” could mean. If it points to one change of clear extent, or all plausible readings support the same size, use that size. If the readings imply different sizes and the excerpt gives no way to choose, record `unknown` for scope and keep any task class the action makes clear.

## Frozen pilot

The local packet is `paired-blind-v1/`. The candidate prompt was written before drawing the sample. The seeded draw selected 48 of 184 distinct eligible payloads in the archived personal-account v4 corpus, spanning 33 sessions. The draw excluded all 84 sessions containing the 317 task IDs from the previous label sets, route inspections and masking rows. Eligible tasks had their own saved answer and a byte-equivalent reconstructed input under the v4 key. The sample unit is a distinct task payload. The draw used sorted task IDs and seed 2026120517.

One Codex reviewer (also the prompt author) assigned class and scope using only the shuffled anonymous excerpts and omission indicators. The reviewer froze the labels before inspecting any selected task's answer. The private review packet contains no model labels, confidence, route or actual configuration. The gold file is `review/labels.csv`; the model inputs are under `inputs/`. Never add the gold, metadata, prior answers or diagnostic examples to a request.

The draw contains 47 direct routes and one accepted offer. The reviewer assigned three unknown/unknown pairs and no known-class/unknown-scope pair. This pilot can measure common decisions, with limited evidence on follow-ups and abstention. No inherited task receives inference. Future targeted edge cases need their own results and denominator. Do not redraw until errors appear, tune on these labels or combine these numbers with the earlier 48.

## Follow-up diagnostic set

`followups-blind-v1/` holds a separate draw of 42 billed tasks from 27 local sessions. No source task, session or full classifier payload overlaps the random 48. The draw also excluded the 317 previously reviewed task IDs. Of the 27 sessions, 25 contain a different task from an earlier historical review.

`prepare_followups.py` selected from the current local parser using seed 2026120523. It screened short prompts for retry wording first, then the accept route, then short action requests referring to prior material, then uncertain acceptances. It drew 10/10, 12/44, 16/64 and 4/23 eligible tasks from those four groups. The screen deliberately includes near misses such as discussing a retry schedule. It covers routes that can receive classifier answers; inherited continuations require a separate routing evaluation.

One Codex reviewer labeled the shuffled excerpts without seeing a saved answer, configuration, route or selection group. `review/labels.csv` records class, scope, accepted-offer and retry flags, plus the evidence for each decision. The labels identify 20 accepted offers, 8 actual retries and 6 cases with an identifiable class and unknown scope. Four other tasks had unknown class and scope. These categories overlap. Use each subset's own denominator. Keep all 42 rows for the diagnostic score, including near misses, and report the random 48 separately.

The model batches contain only anonymous IDs and excerpts. They use the same frozen prompts and schema as the random sample. The results directory for a future run should also be separate. The comparison uses current excerpts, so the archived v4 cache is not a complete baseline for this packet.

```sh
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/followups-blind-v1" verify
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/followups-blind-v1" check-current-inputs
```

## Offline checks

Run from the repository root:

```sh
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" verify
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" check-current-inputs
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" archive "$V4_CACHE"
```

The last command is a descriptive historical baseline. The CLI run had different batching and provider conditions. Its answers cannot substitute for the matched v4 Haiku arm. The score uses the archived task's observed model and effort, a frozen lookup table of the local policy outcomes, and the original confidence threshold of 0.5 for queue flags.

After Claude's fixes, rerun the input check. Inspect any changed IDs locally for route, ownership, excerpt and project eligibility. Keep the archived pilot as historical evidence. For a deployment comparison, make a new version for the same selected IDs, with corrected inputs and actual configuration. Reblind changed excerpts before opening predictions, keep all eligible rows paired, report tasks that left the inference population separately, and report the denominator. Never substitute a new task for one that became inherited or ineligible. Explicitly check data approval before ever submitting personal-account excerpts to a work account.

## Default heuristic

To score the default heuristic against the same gold labels, scan every session without a date filter and pass the scan's `tasks.json`:

```sh
python3 -B -m ccmonitor --no-config --classifier heuristic --out "$HEURISTIC_OUT"
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" heuristic "$HEURISTIC_OUT/tasks.json"
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/followups-blind-v1" heuristic "$HEURISTIC_OUT/tasks.json"
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/followups-blind-v1" heuristic "$HEURISTIC_OUT/tasks.json" --exclude F01,F18,F37,F39
```

The output holds two scores against the reviewer's frozen-policy flags. `frozen_policy` maps the heuristic's class and exported size through each task's frozen policy table, like a model arm; it is the classifier benchmark. Its `scope_match` compares the heuristic's size, which is mostly derived from activity, with the reviewer's request scope. `dashboard_flags` counts the exported verdicts that are exactly `over-provisioned`, which is what the review queue lists after the footprint relax-only rule and the confidence threshold. Do not report `frozen_policy` verdict agreement as dashboard accuracy. Use `--exclude` for aliases that `check-current-inputs` reports as changed, and report both denominators. The command trims spaces around each comma-separated alias, ignores empty entries, and drops each excluded task from both scores once. The output lists the excluded aliases in sorted order.

The command refuses a scan it cannot attribute to the heuristic. It rejects duplicate task IDs, gold tasks missing from the scan, inherited parents missing from it (as in a date-filtered export), cycles in `inherited_from` links, inherited links whose recorded parent source does not match the parent row, and any root label outside `heuristic`, `heuristic (offered action)` and `heuristic (action unknown)`. Model answers, `omitted` rows and `classifier failed` fallbacks are refused, as is a size source other than `footprint` or `unknown`. These errors name the packet alias and a fixed reason, never the rejected value, because a model run writes its backend and model identifier into `source`.

New scans record the lowercase SHA-256 of the exact `tasks.json` bytes in the top-level `usage.json` field `tasks_sha256`. The heuristic scorer reads the task file once. All three commands (`heuristic`, `agreement`, and `diagnostics`) report its digest and a `usage_pairing` status for each heuristic input.

| Status | What the scorer checked |
|---|---|
| `verified` | The companion records the heuristic backend and its digest matches the task bytes scored. |
| `legacy_unbound` | The companion records the heuristic backend and omits the digest. Row sources are checked, but pairing cannot be verified. |
| `absent` | There is no companion. The backend is unchecked and only row provenance is available. |

Any present companion must be readable and contain exactly one `task_fit` finding whose `classifier.classifier` is `heuristic`. A malformed declaration, digest mismatch, dangling link or different backend stops scoring. A readable symlink is checked like a regular file. Even whitespace changes to `tasks.json` change the digest. Identical task bytes satisfy the same digest across runs. The digest checks content consistency and supplies no signature or independent proof of origin.

The heuristic reads the current transcripts, so a parser change can move its labels without changing the frozen excerpts. Keep `$HEURISTIC_OUT` outside the checkout; its `tasks.json` holds request text.

## Compare saved answers offline

Run each command separately for `paired-blind-v1` and `followups-blind-v1`. Agreement uses the frozen route and policy table for each observed task. It can run before anyone opens the blind labels. Diagnostics uses the sealed labels and verifies their digest.

```sh
SCORER=experiments/classifier-comparison/compare.py
PACKET="$EVAL_DIR/paired-blind-v1"
python3 -B "$SCORER" "$PACKET" agreement --left-heuristic "$BEFORE/tasks.json" --right-heuristic "$AFTER/tasks.json"
python3 -B "$SCORER" "$PACKET" diagnostics --heuristic "$BEFORE/tasks.json"
```

Once terminal receipts are available, supply the arm name, its model configuration file and that run’s results directory. Either side can use a different results directory, including two runs of the same arm.

```sh
python3 -B "$SCORER" "$PACKET" agreement --left-arm candidate-haiku "$MODELS_JSON" "$RESULTS" --right-arm candidate-sonnet "$MODELS_JSON" "$RESULTS"
python3 -B "$SCORER" "$PACKET" diagnostics --arm candidate-haiku "$MODELS_JSON" "$RESULTS"
```

`agreement` reports class matches, scope matches and exact frozen-policy verdict matches overall and by route. The denominator for each match count is `paired`. Each selected task falls into one of `paired`, `left_only`, `right_only` or `neither`. A valid failed-batch receipt contributes missing answers. A missing receipt file or an invalid fingerprint stops the command. A heuristic scan missing a selected task fails its provenance check. Add `--disagreement-aliases` for a local list of paired tasks whose exact frozen verdict differed.

Queue changes run from left to right. `frozen_flags` uses each answer’s frozen verdict and the 0.5 confidence threshold. `dashboard_flags` uses the exact exported queue verdict from both scans. It is null when either source supplies only model receipts.

`diagnostics` counts exact verdict matches with the original answer, then with the blind class alone or blind scope alone substituted. Each uses the same frozen configuration and the answered denominator. Class matches have their own denominator in each confidence band. The equivalent-pair distribution covers **all** labeled tasks, including failed predictions. For each task it counts how many possible class/scope pairs produce the blind verdict. Blind unknown scope uses all labels. Predicted unknown scope uses answered tasks.

## Future matched run

Start offline. Verify both packet manifests, check current inputs for drift, and replay the heuristic and any saved answers with the checks above. Generate each arm’s envelope locally. Report the random 48 and the 42 targeted follow-ups separately.

Choose one approved connection to Anthropic models for both packets and all three arms. A personal Claude Code setup can qualify for personal data. A deployment restricted to Bedrock can use its approved AWS route. Before sending any excerpts, obtain approval for the exact data, destination, pinned Haiku and Sonnet versions, and token budget. Record the account type, client and settings privately, including region where applicable. Both Haiku arms use the same pinned version.

The scorer emits a request body and fingerprint. The runner for the selected connection must preserve each arm’s system prompt, schema, batch text and order, low effort, 16,000 output-token cap, and provider-default sampling. Check the mapping and receipt parser offline with synthetic input and a fake client. The production CLI classifier supplies its own prompt and schema. A comparison through the CLI needs a runner that passes the frozen experiment inputs, records which model answered, and accounts for any CLI-added context and tokens. If the route cannot enforce the common settings, revise and freeze the protocol before running any arm.

Keep the packets’ original project batches (up to 25 tasks), rotate arm order by batch and bypass classifier-answer caches. Use one attempt per arm and batch. Keep archived answers for the historical baseline. Report results for the route tested. A separate deployment check can establish whether another route accepts the intended configuration.

This command emits a private envelope locally. Only the inner request body contains model inputs. Keep the temporary IDs (`t0`, `t1`, etc.) and keep real envelopes out of shared logs.

```sh
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" request candidate-haiku batch-01.txt MODEL_ID
```

Store one terminal receipt per batch at `RESULTS/ARM/batch-NN.json`. Record the request fingerprint from the envelope and the verified model ID. Use the provider's schema output for tasks. Use status failed with an empty tasks array for a failed or malformed batch; score as missing across all original tasks. Use one attempt per arm/batch, with SDK auto-retries disabled. Use only verified usage and cost; if a provider failure has unknown token counts, keep the raw failure and disclose that accounting is incomplete before scoring. A null usd is allowed and prevents a cost conclusion.

```json
{"request_sha256":"…","model":"…","status":"ok","tasks":[{"id":"t0","class":"analysis","scope":"medium","confidence":0.8,"reason":"Compares deployment constraints"}],"usage":{"input_tokens":100,"cache_write_tokens":0,"cache_read_tokens":0,"output_tokens":20},"usd":null}
```

Save `models.json` as an object with keys `v4-haiku`, `candidate-haiku`, and `candidate-sonnet`, each mapped to its pinned ID. Score all terminal receipts together:

```sh
python3 -B experiments/classifier-comparison/compare.py "$EVAL_DIR/paired-blind-v1" score models.json RESULTS
```

The primary endpoint is exact policy-verdict agreement across all originally selected, eligible tasks, including abstention reasons. Score every task at every confidence. Report paired gains and losses, class and scope agreement separately, joint agreement, oversized/undersized scope, false unknowns, known labels on reviewer-unknown tasks, and failures. For each model arm, report true, false and missed frozen-policy flags at 0.5. Report actual dashboard flags separately when an exported queue can be replayed. Report wrong actionable flags separately so a change between two abstention reasons cannot be mistaken for correcting a model recommendation.

Report observed input, cache-read, cache-write and output tokens, including billed failed attempts. Where verified costs are available and one arm gains correct verdicts overall, report incremental dollars per net additional correct verdict. For subscription runs without a per-run price, leave USD null. Label any list-price estimate separately. Hold the original task configuration fixed for scoring. A positive result does not establish savings or quality when running the underlying tasks on a cheaper model. A tie, more wrong actionable flags, or only a change in abstention wording gives no reason by itself to adopt a costlier model. Treat small paired differences as inconclusive and examine whether gains cluster in a single session. Set a spending tolerance before a live run if an automatic adoption decision is wanted.
