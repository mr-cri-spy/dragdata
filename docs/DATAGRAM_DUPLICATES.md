# DataGram: finding duplicates, and how accurate it is

DataGram suggests pairs of objects that are probably the same thing. A person decides, and a merge
can be undone. It never merges by itself. This page says how pairs are chosen and how often the
suggestions are right. Code: `src/dragdata/datagram/duplicates.py`.

## How it decides

Each piece of evidence adds or removes weight, and rare agreement counts for more. Sharing a phone
number says a lot. Sharing "Pune", or the word "Traders", says little. This is the Fellegi-Sunter
model, which Splink also uses.

- Names are compared word by word, so order, "M/s", "Pvt Ltd", short forms and typing errors matter less.
- Phone numbers match with or without a country code. Accents, case and punctuation are ignored.
- Amounts and yes/no values are not evidence.
- A pair is suggested when it is more likely than not the same thing. A rare name that appears
  twice is also suggested, unless a nearly unique value such as a tax number differs.

The review queue shows the reasons, such as "Same phone, Similar address, Different city".

## Names in Indian scripts

"कोहिनूर प्लास्टिक्स" and "Kohinoor Plastics Pvt Ltd" are suggested as "Same name in another script". Letters in Devanagari, Bengali,
Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada and Malayalam are read as Latin ones, roughly as people write them, and
then compared by their consonants. Values such as a town are read the same way. English words that are written by sound can be missed when
they differ too much, such as "एंटरप्राइजेज" for "Enterprises". This was tried on a dozen names, not measured on a labelled set.

## What an owner can say

Under **Ontology**, on a type, **Finding duplicates**:

- **When to ask:** when a pair is more likely than not the same thing (the default), also when it is unsure, or only when it is nearly sure.
- **What each property says:** it counts, it does not count, or "if it differs, they are different". The last one fits a GSTIN or a PAN.
  One wrong or swapped digit is not a difference.
- **Learn from what people decide.** Off by default.

Saving compares all records of the type again in the background, not only those of a new file. Suggestions that no longer hold are closed and
come back if they hold again. Pairs that somebody decided about are not asked again.

## Learning from decisions

A shared phone number is strong evidence, unless the business has several outlets with one phone. People see that at once in the review queue.
With learning on, their answers change what each sign is worth in this type: the same phone, another address, another spelling of the name.
It is a logistic regression that starts from the evidence above and moves away from it only as far as the decisions ask for. It runs
inside DataGram, and nothing is sent anywhere.

- It needs 10 decisions, with at least 3 of each kind. The newest 500 count. It is learned again after every 5 more.
- Each decision is first tried with what the others teach. What was learned is used only if it spares people more than twice as many
  questions as it would miss real duplicates. The owner sees both numbers and the signs that changed.
- It can only take suggestions away. Nobody was asked about the other pairs, so nothing is known about them.
- A suggestion says when earlier decisions speak for or against it.

Measured on made-up ledgers where a third of the businesses have two or three outlets with one phone. Some suggestions were
answered at random as a person would, and both ways were graded on the other pairs only:

| Set | Decisions | Before: precision, recall | After: precision, recall |
|---|---|---|---|
| Outlets, first names | 20 | 0.27, 1.00 | **0.89, 1.00** |
| Outlets, first names | 100 | 0.29, 1.00 | **0.87, 1.00** |
| Outlets, other names | 20 | 0.64, 0.99 | **0.91, 0.99** |
| Outlets, other names | 100 | 0.66, 0.97 | **0.97, 0.97** |
| Trade ledger, held back | 60 | 0.94, 0.82 | not used, as it did not help |

The sets are made to have this problem, so they show that learning works and not how much it will help on real data.

## Results

Precision is the share of suggestions that are right. Recall is the share of real duplicates found.

| Test set | Records | Real pairs | Before: precision, recall | Now: precision, recall | Splink: precision, recall |
|---|---|---|---|---|---|
| Trade ledger, held back | 1,723 | 223 | 0.03, 0.76 | **0.95, 0.87** | 0.94, 0.80 |
| Restaurants | 864 | 112 | 0.85, 0.78 | **0.93, 0.91** | 0.87, 0.99 |
| Febrl 1, people | 1,000 | 500 | 0.99, 0.69 | **1.00, 1.00** | not run |
| Febrl 2, people | 5,000 | 1,934 | 0.75, 0.64 | **1.00, 1.00** | not run |
| Febrl 3, people | 5,000 | 6,538 | 0.92, 0.61 | **0.99, 0.99** | 1.00, 1.00 |

"Before" compared names only, and only when the first three letters agreed.

**Read these with care.**

- Only the restaurants are real records. The trade ledger is made by
  `scripts/measure_duplicates.py`, and Febrl is a public set of invented people.
- The ledger reuses few names on purpose, to be hard. That is unusually harsh on the old method.
  The restaurant and Febrl rows are the fairer comparison.
- Constants were chosen on a separate ledger (`trade-dev`) with other names. The rule for a rare
  name that appears twice was added after the public sets had been looked at. It cost Febrl 3 a
  little precision and was kept because small workspaces need it.
- None of this is a customer's data. Decisions people make in the review queue are the next source
  of labelled pairs, and DataGram can now [learn from them](#learning-from-decisions).

### Long lists

In a long list even a full name is shared by many, so fewer pairs share something rare. From 20,000 records on, records that share the same
two common things are compared as well, such as a name word and a pincode, if at most 10 records share both. Such a pair needs twice the odds.

| Made-up ledger, held back | Real pairs | Without this: precision, recall | Now: precision, recall | Time | Memory |
|---|---|---|---|---|---|
| 69,053 records | 9,053 | 0.99, 0.68 | **0.95, 0.81** | 14 s | 160 MB |
| 100,113 records | 13,113 | 0.99, 0.69 | **0.94, 0.80** | 28 s | 240 MB |

Time and memory are for comparing all records once, on one core of a development machine. The first ledger was also loaded as a file into PostgreSQL: 59 s to load, then 22 s in the background until
the suggestions were there. The settings were chosen on the
`large-dev` ledger. `python scripts/measure_duplicates.py --large 87000` runs the last row again. A list with several ledgers' worth of
businesses is easy to invent and does not show how a real one of this size behaves.

## Why Splink is not included

Splink 5.0.0 (MIT licence) was run on three of the sets with settings written by hand for each one.
It was better on two and worse on one, by F1 differences of 0.01 to 0.04. It needs settings for each
kind of data and brings DuckDB and pandas. DataGram has to work on columns it has never seen, so the
small built-in version stays.

## Run it again

```
python scripts/measure_duplicates.py
python scripts/measure_duplicates.py --public DIR
```

The tests fail if accuracy on the two ledgers falls. For the public sets, save these files in `DIR`:

- `dataset1.csv` to `dataset3.csv`, from
  [recordlinkage](https://github.com/J535D165/recordlinkage/tree/master/recordlinkage/datasets/febrl)
- `fodors.csv`, `zagats.csv` and `matches_fodors_zagats.csv` (saved as `gold.csv`), from
  [py_entitymatching](https://github.com/anhaidgroup/py_entitymatching/tree/master/py_entitymatching/datasets/end-to-end/restaurants)

They are not copied into this repository.

## Limits

- Only the 100,000 most recently updated objects of a type are compared.
- A type with more than 20,000 objects is compared in the background after a file is loaded, at most every ten minutes. The file's summary
  says so. Up to that size, the suggestions are there when the file is done.
- Two records are compared only if they share something that at most 60 records have: the first
  four letters of a name word, or a value. Most missed ledger pairs share nothing that rare. In [long lists](#long-lists), two common things together count too.
- Objects whose title is only an identifier, such as an order number, are skipped.
- Names in scripts from outside India, such as Arabic or Chinese, are not matched with Latin ones.
- Suggestions already in a workspace keep their old score until an owner has all records compared again.
- Records of different types, such as a customer and a supplier, are not compared with each other.
