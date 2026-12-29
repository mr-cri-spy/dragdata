# DataGram automatic requests

A rule finds things that need attention. An action changes something. An automatic request joins the
two: when an object starts to match the rule, DataGram fills in the action and puts it in the review
queue. For example, when an invoice becomes overdue, ask to chase it by phone.

Owners set these up on the Metrics and rules page. The form shows how many objects match today before
anything is turned on.
In a [draft](DATAGRAM_DRAFTS.md) one can be prepared together with its rule and its action. It asks for nothing until the
draft is made.

## What it will and will not do

- **It never changes the graph itself.** Every request waits for a person, even when people may run
  that action directly. Once approved, it is recorded and can be undone like any other action.
- **It asks once.** An object is not asked about again while it keeps matching, whatever the person
  decided. If it stops matching and later matches again, that is a new request.
- **It takes back stale requests.** If an invoice is paid before anyone decides, the waiting request
  is marked `withdrawn` and leaves the queue. A request that has stopped being true but is not
  withdrawn yet cannot be approved: the rule is tried again at that moment.
- **It cannot flood the queue.** At most 50 requests of one automation wait at a time. The rest
  follow as people decide those.
- **It sees what a viewer sees.** A rule or action that uses a property hidden from viewers does not
  run, because a request would give away what the hidden value is. If you hide a property later,
  requests from rules that read it disappear for everyone who may not see it, in the queue and in the
  history of actions.
- **It says why it did not ask.** If the action's own checks refuse an object, the page shows the
  reason. The object is tried again after it or the action changes.
  If the reason was its linked records, it is tried again at every check.

No model is called. The same data and rule always give the same requests.

## When it checks

After each file or scheduled pull finishes, and every 15 minutes, because a rule such as "due before
today" can start to match without new data. Edits made by hand are picked up by the 15-minute check
or by **Check now**. During a long upload the worker still checks one rule a minute between files. On hosting that sleeps when idle, checks wait until the service wakes.

If the rule is deleted, the action is retired, or a property they use is removed, the page shows the
problem. Requests already waiting stay, and can still be approved.

## API

All paths start with `/api/dg/workspaces/{ws}` and need the owner role.

| Call | Does |
|---|---|
| `GET /automations` | All of them, with the last check and how many requests are waiting |
| `POST /automations/preview` | How many objects match today. Stores nothing |
| `POST /automations` | Turn one on: `{"rule": "overdue", "action": "chase", "parameters": {"how": "Call"}}` |
| `PATCH /automations/{id}` | Pause or resume: `{"active": false}` |
| `POST /automations/{id}/check` | Check now |
| `DELETE /automations/{id}` | Stop it. Requests already waiting stay in the queue |

Its requests carry `via: "rule"`. When one is approved, webhooks send `action.applied` as usual, with
`requested_via` set to `rule`.

## Limits today

- The inputs are the same for every object. They cannot be calculated from the object's own values,
  and an action that uses a saved query cannot be asked for by a rule.
- It cannot apply a change without a person, and it does not send email or chat messages.
- One rule and action pair can be used once per workspace, and a workspace can have 50 of them.
- Each check reads every object of the type, as rules do.
