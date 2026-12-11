# Project brief

## The question

A tax return is not a flat document. It is the end of a chain of evidence, definitions, decisions and calculations. The same printed line or box can change meaning or calculation treatment between tax years. DragData is being built to make that chain explicit and inspectable.

## Intended outcome

Given source documents and a selected tax year, the system should show which source documents and fields were considered; how each field was interpreted; which tax concept it represents; which IRS authority and rule version applies; which calculation consumed the inputs; which output field received the result; and what remains uncertain or needs review.

## First milestone

Use the supplied 2025 MFJ package as a private validation case. Build the ontology and dependency model first, then implement a safe demonstrator with synthetic values. The real documents are not copied into this public repository.

## Success

A reviewer can start from a final output field, traverse backwards to its inputs and rule source, and understand the calculation. The reviewer can also select another tax year and see a separate form/rule version rather than having historical meaning overwritten.

## Boundaries

The first milestone is not a complete tax-preparation product. It does not file returns, provide taxpayer-specific tax advice, or claim full IRS rule coverage. Any real return workflow requires qualified tax review, security controls, a documented rule-approval process and independent validation.
