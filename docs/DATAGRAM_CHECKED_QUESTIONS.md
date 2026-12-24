# Checked questions: is the answer still right?

People and AI agents ask DataGram questions and act on the answers. A change to a metric, a formula or a name can make a
good answer wrong without anybody noticing. A checked question is a question kept together with what its answer must be.
You can ask all of them again at any time, and you see the ones that would break before a change is made. It is the same
idea as Evals in Foundry.

## Keeping one

1. On **Search and ask**, ask a question. When the answer is right, choose **Keep as a checked question**. You can also
   choose **New** under Checked questions and write one yourself.
2. Say at least one of these:
   - what the answer **must say**, such as `1,025,000`. Whole words and whole numbers are compared, so `30` is not found in
     `130` or `30.5`. Capitals, extra spaces and the commas inside a number make no difference.
   - which objects it **must find**, by their title.
   - what must **never** be in it. This looks at everything that is given with the answer, not only at the sentence.
3. Choose who is asking: an **agent**, who gets only what everyone may see, or an **owner**. With an agent and a "never"
   you can check that something hidden stays hidden.

**Ask all again** asks every one and says which are right. A wrong one shows what is missing and what the answer is now.

## Before a change is made

When you look at what a [draft](DATAGRAM_DRAFTS.md) or a [proposed change](DATAGRAM_REVIEWED_CHANGES.md) would do, an
owner also sees which checked questions would get a wrong answer, with the answer before and after. Nothing is stopped:
the owner decides. If the new answer is the right one, make the change and then correct the checked question.

## Who sees them

Only owners. What a check expects can itself be a value that others may not see. The audit log says that one was saved or
deleted, and by whom, but not what it says.

## What it does not do

- It checks the answer that DataGram works out from the graph, which is also what an agent gets from the `ask` tool. It
  does not call a language model, so it costs nothing, and it does not judge how a model words its reply. Foundry's Evals
  can test functions that use a model, and can compare models. This cannot.
- An answer that changes when data arrives, such as a running total, is wrong again after the next file. Keep questions
  whose answer should stay the same, or check a part of the answer that does.
- Nothing asks them on a schedule or sends a message when one breaks.
- A workspace can keep 100. Before a change they get about eight seconds, and a question that takes longer is given up. The page says how many were
  tried.
