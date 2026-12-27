# TDS Recovery

In India a business customer often keeps back a part of an invoice as tax (TDS) and pays it to the tax office in the
supplier's name. The supplier can claim it only when the customer has reported it, and the tax credit statement shows it
(Form 26AS, or Form 168 from tax year 2026-27). When a customer forgets, or reports it wrongly, the supplier has to notice and ask.

**Solutions, TDS Recovery** answers three questions: what is missing, whom to ask now, and until when it can be put right.

## The files

| File | Where it is from | What is read |
|---|---|---|
| Tax credit statement | the tax site, as text: the zip file as it is, or the `.txt` in it. The same table as Excel or CSV works too | the ordinary TDS part. Other parts are left out, and the page says so |
| TDS in the books | the TDS receivable ledger, for example from Tally, as Excel or CSV | the date, the customer, the amount and the invoice number |
| Invoices and receipts | the [CashFlow](CASHFLOW_INTELLIGENCE.md) page | payments that are short by exactly one rate of TDS, which nobody booked |

The page asks for the password of a zip file. For a file from the tax site it is usually the date of birth, or the date of
incorporation, as eight digits. It opens the file once. It is sent in a header, so that it is in no log, and it is not kept.

Before a file is used, a person sees whose statement it is, how much was read, what it replaces, and each line that could
not be read. A new file takes the place of the old one for the same tax years, and is refused if someone else changed them in the meantime. If a statement does not say on which day it was
made, the person says it. The PAN and the address are not kept, also not in the name of the file. A PDF is
refused, because an amount in the wrong column would go unnoticed.

A statement prints a total for each customer, and in some copies one for all customers. The lines that were read are added up and compared
with them: amount paid, tax deducted and TDS deposited. A difference of one rupee or more counts as a line that cannot be read,
so that nobody is asked for tax because a file was misread. If every total agrees, the page says so. If a total could not be
compared, the page does not say that it agrees.

## The results

| Result | Meaning | What to do |
|---|---|---|
| Not reported | The customer should have reported it, and the statement does not show it | Ask |
| Reported, not final | The deposit was not found, is provisional, or is too small | Ask |
| Get a newer statement | The statement is older than the customer's last day to report | Download it again first |
| Lines cannot be read | It is not there, but lines of the statement were left out when the file was read | Repair the file first |
| Not due yet | The customer still has time to report this quarter | Wait |
| Found | It is there | Claim it |

Entries that take back an earlier one are subtracted first. Sums are matched one to one when they are equal to the rupee, or as the whole of what is left in a quarter or a year. No AI takes part, and each
result names the file and the line it comes from.

A customer may report under another name. The page then asks who that is, and shows whose missing sums are equal. A person
decides. A customer with such an equal sum has a warning before the letter is written.

## Asking

The letter is made from the figures: the invoices, the quarter, the total and the last day to correct. A person changes it
and sends it. DataGram sends nothing itself. **I have sent it** keeps the date and the amount of
that letter, the email address for this customer, and the name and firm that the person signs with, so that the next letter
has them. Only a person who may write letters sees the address, and the log does not have it. **Working paper** is an Excel file for the client's folder: a summary, whom to ask, each sum with its
result and its source, and what the books do not show.

What to do next follows from the letters and the day of the statement:

| Next | When |
|---|---|
| Write a letter | nobody asked, or more is missing than the last letter asked for |
| Wait | the last letter is less than three weeks old |
| Get a newer statement | three weeks are over, and the statement is older than that. It cannot show whether the customer corrected it |
| Send a reminder | a statement made after the three weeks still does not show the tax. The letter names the day of the last one |
| Too late to correct | the last day to correct is over for all of it |

The three weeks are our own choice (`REMIND_AFTER`), and no rule of law. **Put right** is what a letter asked for and the statement shows now.

**All my clients** is for an accountant who keeps one workspace per client. It lists every workspace with a TDS file that the
person may see, with the sum to ask for and the first last day. **What to do next** above it lists the
customers of all clients in one table, the most urgent first, and the letters can be written from there.

**Add many clients** takes the statements and the TDS ledgers of any number of clients at once. A statement goes to the client
with the name it is made out to. A ledger goes to the client whose name stands above its table or in the name of the file. If
that is not exactly one, the person chooses, or it becomes a new client. Nothing is
kept before a person agrees, and what would be replaced is shown for each file.

The list keeps the row of each client (`tds_summary.py`) until a file, a record, a letter or a name changes, or until a day comes
that changes the result. With 100 clients of 2,000 lines each it opened in 0.02 seconds on a developer machine, and in 6 to 7
before. The first look works the rows out, and shows them in parts if that takes longer than five seconds.
The table `tds_summaries` can be emptied at any time. Do so after running an older version on the same database, since that does not keep the rows up to date.

**Load an example** shows a made-up company. It is kept apart from the CashFlow data, and goes when a real file is added.

## The free check, without an account

`/app/tds-check` checks one company and needs no account. The person's files are read **in the browser** and are not uploaded:
the page loads Python as WebAssembly ([Pyodide](https://pyodide.org), MPL-2.0) and the same rules as the server, and needs no internet after that.

| What | How it is kept true |
|---|---|
| The page cannot send a file | The browser enforces `connect-src 'none'` for the page. Only its worker may load from this server, and it gives up its network functions once it is ready |
| Nobody else is contacted | Python, the fonts and the rules come from the same server |
| It gives the same results as the server | `/app/tds-check/rules.zip` is made from the installed files (`check_site.py`), so there is no second copy of the rules |

`tests/datagram/test_tds_check.py` runs the zip file without any other package, and `scripts/tds_check_acceptance.py` uses the page in
Chromium with the internet off. Compared with the account, it has no invoices and receipts, no list of clients, and remembers nothing: closing the page forgets everything.

**Layout of a file.** If a file cannot be read, or is read wrongly, the person can look at its layout and send it to us.
Names become `Aaa`, digits `9`, and a PAN or a TAN `<PAN>` or `<TAN>`. Only words that tax files use in their headings are kept, also where
one is part of a name, such as Bank. DataGram does not send it (`tds_shape.py`).

## Who may do what

Viewers can read the page. Editors add files, link names and write letters. If a field of CashFlow is hidden from someone, or
their rows are limited, the page is closed to them.

## What has not been checked

- The columns, the dates, the status letters and the part titles follow the guide of the tax site (TRACES) and a public sample of the
  PDF. The guide does not describe the text file itself. Its layout was compared with public descriptions: a
  [question on Stack Overflow](https://stackoverflow.com/questions/68580694) shows the headings and the order of a file for 2018-19, and the
  page of [another reader](https://calcguru.in/form-26as-to-excel/) names what differs from tax year 2026-27 on (the heading "Tax Year", payment
  codes of four digits, Form 121) and that entries taken back stand in brackets. Made-up files with all of this are read. A file from a real
  taxpayer was not tried yet.
- That a total counts every line, whatever its status, follows [the guide of a program](https://xmatix.com/docs/finance/tax-center/tds-reconciliation/)
  that compares the same totals. It was not seen in a document of the tax department.
- The password of a company's file, the date of incorporation, is what tax publishers say. The guide names only the date of birth.
- The last day to correct is two years after the end of the tax year in which the customer's report was due (Income-tax Act 2025,
  section 397(3)(f)). This follows the wording of the section on a site that reprints the Act. The PDF of the tax department
  could not be opened from here, so an accountant should confirm it before anyone relies on it.
- This is a comparison of files, and not tax advice.

The rules are in `tds.py`, the reading of files in `tds_files.py`, the Excel file in `tds_paper.py`, and the API in `tds_api.py`.
