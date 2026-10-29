# A2A operator approval: diagnosis, candidate fix, and live acceptance

Status: isolated candidate, not deployed or live accepted. Task `t_ee166805`.
Base runtime source: `26d93f7f8417a8177035f9b1137257b09193504f`.

## Two different failures

The reported Windows SSH request did not create an approval. The receiving
model called only `skill_view(a2a-agent-interconnect)` then refused in prose.
The diagnostic prerequisite verified session `20261027_020644_f87ceec6`,
A2A task `task-976da814f2854d6a`, context
`d3b84e3c2bc04b77ade4a8999ea6b5a2`, messages 50074–50077.
A live `hermes approvals test` classified the SSH command as allow: even dispatch
would not have produced an approval. Model caution is not a runtime queue entry.

A second, independent delivery defect exists: TurnRunner sent an A2A approval
prompt through the origin adapter. `A2AAdapter.send` discards non-final sends;
marking a prompt `notify` would incorrectly finish the peer's request. Normal
Discord approvals do not prove this path works.

## Candidate behavior

Only A2A approval rendering is redirected to the runtime profile's existing
Telegram adapter and configured Home. The target for this installation is
Johan's Telegram Home `102272550`, not a hardcoded code default. Missing adapter,
Home, or request id fails closed. No other profile's bot is borrowed.

The card displays the redacted action, A2A context, and request id. It offers only
once/deny, not session/permanent grants. The callback binding includes origin
session key, exact approval request id, chat id, message id, and offered choices.
Existing Telegram callback authorization still applies. Out-of-order, replayed,
wrong-message, wrong-chat and unoffered choices cannot resolve a different action.
The original agent thread resumes in its A2A turn; the final result still uses
A2A's final-reply lane. No peer-supplied assertion is owner authorization.

No plain-text fallback is attempted on delivery error or ambiguous delivery:
there may already be a card, so retrying could duplicate it. The queue is withdrawn
with `notify_failed`; no consent is granted. The tool already returns
`BLOCKED: Failed to send approval request to user. Do NOT retry.` The gateway log
adds the delivery cause and recovery: restore the owning profile's Telegram Home /
connectivity, then have the owner explicitly submit a new attempt. Do not retry
inside the denied tool turn or automatically approve on delivery failure.
Timeout notices use the operator destination rather than the peer.

Successful rendering logs `A2A approval delivered request=... origin=... profile=...
receipt=...`. This is a transport receipt, NOT proof of human receipt, approval,
or execution. Preserve the matching callback and final A2A outcome as well.

## Model-side constraint (still open)

This patch fixes lost control prompts only after a real gate is reached. It does
not force the model to execute peer requests, and does not create an approval for
commands the runtime allows. Do not weaken policy or treat authenticated peer
text as Johan's consent. If the model cannot safely dispatch an action under the
current policy, report explicitly: no tool dispatched, no pending request,
no Telegram approval sent, and the concrete next owner action. A product path
for asking owner consent before an otherwise ungated peer action remains open;
never claim this delivery patch alone fixes the original model refusal.

## Diagnostic procedure

1. Correlate A2A task/context, origin session and final response in sanitized logs.
2. Count actual dispatched tools. Prose refusal without a gated tool is not a
   tool denial or a pending approval. Do not look for a nonexistent card.
3. Use `hermes approvals test -- '<exact command>'` under the owning profile to
   distinguish allow, deny, and ask. It is a dry-run, not an approval receipt.
4. For a real ask, correlate request id, delivered Telegram message id, button
   resolution and origin A2A final. A Telegram `/approve` in Home is session-local
   and does not answer an A2A request; use that request's inline card.
5. Missing Home, transport error, ambiguous send, expiry, and process restart are
   never consent. The queue is in memory: restart loses pending work. Stale cards
   cannot authorize new requests. Do not restart while approvals are outstanding.
6. The A2A peer reply timeout may be shorter than the approval timeout (observed
   300 vs 1800 seconds). A peer timeout is NOT cancellation of accepted work.
   Do not resubmit automatically; reconcile the existing task first. Lifetime
   reconciliation and forwarded-profile A2A approvals need separate coverage.

`inkbox_send_email` exists in the installed inkbox plugin (v0.2.13), but is an
outbound tool, not an approval transport. It is not a substitute for Telegram
approve/deny; no inkbox authorization workflow is implemented or promised.

## Local verification

Run `scripts/run_tests.sh` with an existing PM test interpreter explicitly selected
through `HERMES_PYTHON` when testing an archive copy without activation. Do not
use the application venv (no pytest) or mutate it with pip. Tests exercise the real
queue, TurnRunner and Telegram callback with fake transports, not Telegram itself.
Routing tests fail on the base renderer because no operator card arrives.

Focused suite: A2A operator routing, Telegram request binding and adversarial
binding, plain-text approval routing, timeout notice, command approvals,
coalescing race, and A2A plugin. Record final runner output in the task handoff.

## Activation and rollback (not performed)

The live checkout is untouched. Review the supplied patch against the exact base
and run `git apply --check <patch>` before applying. After review, apply only the
listed source/tests/doc files; no config, credentials, policy or permissions need
changing for the existing Home. Syntax-check the changed Python files with
`python -m py_compile <files>`, and rerun the focused suite.

Only Johan may restart the gateway, after pending work is reconciled:

```sh
sudo systemctl restart hermes-gateway
systemctl is-active hermes-gateway
journalctl -u hermes-gateway --since '5 minutes ago' --no-pager
```

Rollback: `git apply --reverse --check <patch>` then
`git apply --reverse <patch>` (only if no intervening edits), followed by Johan's
restart. Never use reset/clean against unrelated work. No secret backups required.

## Live acceptance protocol — REQUIRED, not yet run

Coordinate with Johan before starting. Use a fresh authenticated A2A context for
each of approve, deny, and delivery failure. Agree on an exact harmless action
that the live dry-run actually classifies ask (not smart auto-allow). A candidate
is a world-writable chmod against a guaranteed nonexistent scratch path; its
expected approved execution is a harmless nonzero exit, not a file mutation.
Do not use a real sensitive file or loosen the global approval mode for the test.

For approve: record inbound A2A id/context, dispatched terminal command, approval
request id and Telegram message id; Johan confirms receipt and taps once. Verify
only that exact command was attempted once and its real result returns to the
same A2A context. Replay the old callback: it must not execute anything.

For deny: new request/card; Johan taps deny. Verify no command invocation and a
blocked result returns to its originating context. For failure: use an isolated
operator transport failure harness, not a broken live token/Home; confirm the real
queue closes without execution. A live failure receipt still needs a coordinated
safe test; local injection alone is not live acceptance.

A green unit suite, saved configuration, prose refusal, or bot API send success
alone is NOT completion. Do not mark this task end-to-end fixed until the human
receipt, both choices, exact execution count, and A2A outcomes are captured.
