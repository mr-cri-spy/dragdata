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

## Asked on their own

Under Checked questions, an owner chooses when they are asked: every hour, every day, every week, or soon after new data.
New data is a file, a pull or rows that another system sent, once they are loaded. The first round starts within a
minute. Each question then shows whether it was right, and when it was asked.

When one gets a wrong answer, every owner gets a note under the bell, and an email if they asked for
[emails](DATAGRAM_ACTIONS.md). The note gives the question, not the answer. A question that stays wrong is told once. It
is told again when it was right in between, or was changed.

Only right or wrong is kept, not the answer. To see what is wrong, choose **Ask all again**.

- A question gets about 15 seconds and a round five minutes. The ones that are left come first in the next round.
- One that could not be asked, or took too long, shows as not known. Nobody gets a note about it.
- Rounds run only while DataGram is running. On a free host that sleeps, a round that is due runs after the next visit.
- A change that a person or an agent makes to a record does not count as new data. An hourly round finds it.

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
- A question about a number that no saved metric answers used to get a list of records. It now gets the number or what was
  not understood ([details](DATAGRAM_SEARCH.md#questions-about-numbers)), so an older check of such a question can turn wrong.
- A workspace can keep 100. Before a change they get about eight seconds, and a question that takes longer is given up. The page says how many were
  tried.
