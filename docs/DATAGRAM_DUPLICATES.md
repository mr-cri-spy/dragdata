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
  of labelled pairs.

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

- Only the 20,000 most recently updated objects of a type are compared.
- Two records are compared only if they share something that at most 60 records have: the first
  four letters of a name word, or a value. Most missed ledger pairs share nothing that rare.
- Objects whose title is only an identifier, such as an order number, are skipped.
- Names in different scripts, such as Hindi and English, are not matched with each other.
- Suggestions already in a workspace keep their old score. New files use the new method.
