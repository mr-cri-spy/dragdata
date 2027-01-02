"""What kind of personal or confidential content a column holds, told from its name and its values.

No AI is used. A tax number, an Aadhaar number, an IFSC code and an IBAN have a fixed form, and two of them a check digit.
Everything else is told from the words in the column's name. Security labels use it, so that a new file with salaries
is covered the moment it is loaded.
"""
from __future__ import annotations

import re
from typing import Any

from . import lists

KINDS = {
    "email": "Email addresses",
    "phone": "Phone numbers",
    "address": "Postal addresses",
    "birth": "Dates of birth",
    "identity": "Aadhaar, passport and other identity numbers",
    "tax": "PAN, GSTIN and other tax numbers",
    "bank": "Bank accounts, IFSC and IBAN",
    "pay": "Salaries and pay",
}
_WORDS = {
    "email": {"email", "emails", "mail"},
    "phone": {"phone", "phones", "mobile", "whatsapp", "telephone", "cellphone", "landline", "fax"},
    "address": {"address", "addresses", "street", "addr"},
    "birth": {"dob", "birthday", "birthdate", "dateofbirth"},
    "identity": {"aadhaar", "aadhar", "adhaar", "adhar", "passport", "ssn", "uidai", "voterid"},
    "tax": {"pan", "gstin", "gst", "tan", "vatin", "tin", "ein"},
    "bank": {"iban", "ifsc", "swift", "upi", "bankaccount"},
    "pay": {"salary", "salaries", "ctc", "wage", "wages", "payroll", "stipend"},
}
_PAIRS = {("date", "birth"): "birth", ("birth", "day"): "birth", ("bank", "account"): "bank", ("ac", "no"): "bank",
          ("routing", "number"): "bank", ("sort", "code"): "bank", ("cell", "number"): "phone", ("contact", "number"): "phone",
          ("contact", "no"): "phone", ("whats", "app"): "phone", ("social", "security"): "identity", ("voter", "id"): "identity",
          ("driving", "licence"): "identity", ("driving", "license"): "identity", ("take", "home"): "pay", ("tax", "id"): "tax"}
_NOT_TAX = {"amount", "rate", "percent", "percentage", "value", "total", "paid", "payable", "due", "date"}  # gst_amount is no number of a person
_FORMS = {
    "tax": re.compile(r"([A-Z]{5}\d{4}[A-Z]|\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d])"),
    "bank": re.compile(r"([A-Z]{4}0[A-Z\d]{6}|[A-Z]{2}\d{2}[A-Z\d]{11,30})"),
    "phone": re.compile(r"\+\d{1,3}[ -]?\(?\d[\d ()-]{6,14}"),
    "email": re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"),
}
# Verhoeff, the check digit of an Aadhaar number
_D = ("0123456789", "1234067895", "2340178956", "3401289567", "4012395678", "5987604321", "6598710432", "7659821043",
      "8765932104", "9876543210")
_P = ("0123456789", "1576283094", "5803796142", "8916043527", "9453126870", "4286573901", "2793806415", "7046913258")


def _aadhaar(text: str) -> bool:
    digits = re.sub(r"[ -]", "", text)
    if not re.fullmatch(r"[2-9]\d{11}", digits):
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = int(_D[c][int(_P[i % 8][int(ch)])])
    return c == 0


def by_name(name: str) -> set[str]:
    words = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower())
    out = {kind for kind, listed in _WORDS.items() if listed & set(words)}
    pairs = set(zip(words, words[1:])) | set(zip(words, words[2:]))
    out |= {kind for pair, kind in _PAIRS.items() if pair in pairs}
    if "email" in out or {"ip", "web", "url", "mac"} & set(words):
        out.discard("address")
    if _NOT_TAX & set(words):
        out.discard("tax")
    return out


def by_values(values: list[Any]) -> set[str]:
    """Kinds that at least four in five of the filled cells have the form of."""
    texts = [str(v).strip() for v in lists.flat(values[:2000]) if v not in (None, "")]
    if not texts:
        return set()
    need = 0.8 * len(texts)
    out = {kind for kind, form in _FORMS.items() if sum(form.fullmatch(t) is not None for t in texts) >= need}
    return out | ({"identity"} if sum(map(_aadhaar, texts)) >= need else set())


def by_groups(held: list[Any], kind: str) -> set[str]:
    """What the values of a list hold. Each field of a group is looked at by itself: a name beside every email address does not hide them."""
    fields = lists.fields(kind)
    if not fields:
        return by_values(held)
    groups = [g for v in held for g in lists.each(v)]
    loose = by_values([g for g in groups if not isinstance(g, dict)])
    return loose.union(*(by_values([g.get(n) for g in groups if isinstance(g, dict)]) for n in fields))


def of(prop: dict) -> set[str]:
    """What a property of the ontology holds. Its values were looked at when each file was read.

    A former name counts too, so that a new name uncovers nothing."""
    return set().union(*(by_name(n) for n in (prop["name"], *(w["name"] for w in prop.get("was") or ()), *lists.fields(prop.get("type"))))) | {k[6:] for k in prop.get("semantic") or [] if k.startswith("holds:")} | (
        {"email"} if "email" in (prop.get("type"), *lists.fields(prop.get("type")).values()) else set())
