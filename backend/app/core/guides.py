"""What records.py cannot know from a table alone: the everyday words of one kind of document.

A guide only names columns and the words people use for them. Finding rows, dates, sums and
the rest is the same for every table, so a kind of document without a guide still works for
questions that use its own column names and row text. To support a new kind, add a Guide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Guide:
    name: str
    columns: dict[str, str]        # role -> pattern for a column's printed name
    words: dict[str, str]          # role -> pattern for the words people use for it in a question
    needs: tuple[str, ...]         # it is this kind when it has a date column and one of these roles
    level: tuple[str, ...] = ()    # roles that are a level at a moment, never added up


BANK = Guide(
    "bank statement",
    columns={"out": r"\b(money out|paid out|withdrawals?|debits?|payments?|dr)\b", "in": r"\b(money in|paid in|deposits?|credits?|receipts?|cr)\b",
             "balance": r"\bbalance\b", "amount": r"\b(amount|value)\b"},
    words={"balance": r"\b(balances?|(do i|i|money) have( left)?|have left|(is|money) left)\b",
           "in": r"\b(received?|deposit(s|ed)?|(came|come|coming|comes|paid|money) in|earn(ed|t|ings)?|incomes?|incoming|credited|(send|sent|gave|give|paid|pay) me|did i get|i got)\b",
           "out": r"\b(spen[dt]|spending|spends|pay|pays|paid|payments?|withdr[ae]wn?|withdrawals?|debited|purchases?|bought|buy|outgoings?|expenses?|(went|go|going|money) out)\b"},
    needs=("balance",), level=("balance",))

GUIDES = [BANK]

# The lines under an invoice's items, in the words people use for them. First match wins.
INVOICE_LINES = [
    ("grand_total", r"\b(with|including|incl|after|plus|and)\b.*\b(tax(es)?|vat|gst)\b"),
    ("subtotal", r"\bsub ?total\b|\b(total|amount|price|cost|bill)\b.*\b(before|without|excluding|excl|ex|minus)\b.*\b(tax(es)?|vat|gst)\b|\bnet (total|amount)\b"),
    ("tax", r"\b((sales|total) )?(tax(es)?|vat|gst)\b|\b[cis]gst\b"),
    ("grand_total", r"\b((grand|final|whole|full|invoice|bill|overall) )?(total|bill)( (amount|due|cost|price|payable|to pay))*\b"
                    r"|\b(amount|balance) (is )?(due|payable|owed|owing|to pay)\b|\b(have|need) to pay\b|\bowed?\b"
                    r"|\bhow much (did|do|was|is|should|must)\b.*\b(spen[dt]|pay|paid|cost|invoice|bill)\b"),
]
# A question about these lines has no other words than these and ordinary ones. "Printer" means it is about an item.
INVOICE_WORDS = frozenset("""invoice bill receipt document total subtotal sub grand final whole full overall net sales tax taxes vat gst
before without excluding excl ex minus with including incl included after plus due payable owe owed owing balance need must should""".split())


def guide_for(names: dict[int, str], has_date: bool) -> tuple[Guide | None, dict[str, int]]:
    """The guide that fits these columns, and which column plays which role."""
    for g in GUIDES:
        roles: dict[str, int] = {}
        for role, pattern in g.columns.items():
            found = [c for c, name in names.items() if re.search(pattern, name, re.I) and c not in roles.values()]
            if len(found) == 1:
                roles[role] = found[0]
        # Either money in and out have their own columns, or one signed amount holds both.
        if has_date and all(r in roles for r in g.needs) and ({"in", "out"} <= roles.keys() or "amount" in roles):
            return g, roles
    return None, {}
