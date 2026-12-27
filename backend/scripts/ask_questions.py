"""Questions worded the way people really ask, about eval_ask.py's sample tables.

(question, rows that must be among the numbers shown, only those rows?)
[] = the tables cannot answer it, so no number may be shown as the answer.
With "only", showing any other row counts as wrong. Broad questions may show more.
A tuple of questions is a conversation: the last one is graded.

Both lists were written before the first run. TUNE may be used to improve Ask; FINAL must not be.
"""

REV, GP, OP, NP = "Revenue", "Gross profit", "Operating profit", "Net profit"
TA, TL, TE, CASH = "Total assets", "Total liabilities", "Total equity", "Cash and equivalents"
TCA, TCL = "Total current assets", "Total current liabilities"
ONLY, BROAD = True, False

NATURAL_TUNE = [
    ("what was the growth from last year", [REV, NP], BROAD),
    ("how is the company doing?", [REV, NP], BROAD),
    ("did we make more money than last year?", [NP], BROAD),
    ("is the company profitable?", [NP], BROAD),
    ("what are the biggest expenses?", ["Cost of sales"], BROAD),
    ("give me a summary", [REV, NP], BROAD),
    ("how much debt does the company have?", ["Long-term borrowings", "Short-term borrowings"], BROAD),
    ("can the company pay its short term debts?", [TCA, TCL], BROAD),
    ("what changed the most?", [REV], BROAD),
    ("revenue growth", [REV], ONLY),
    ("how much did profit grow", [GP, OP, NP], ONLY),
    ("what was the profit?", [GP, OP, NP], ONLY),
    (("What was revenue in 2025?", "and what about 2024?"), [REV], ONLY),
    (("How much did revenue grow in 2025?", "and net profit?"), [NP], ONLY),
    ("list all the assets", ["Inventories", "Property, plant and equipment"], BROAD),
    ("are sales going up or down?", [REV], ONLY),
    ("what does the company owe?", [TL], BROAD),
    ("how much cash is left", [CASH], ONLY),
    ("why did profit go up?", [NP], BROAD),
    ("tell me about costs", ["Cost of sales"], BROAD),
    ("how much is the company worth", [TE], BROAD),
    ("what margins does it have", [GP, NP, REV], BROAD),
    ("compare this year with last year", [REV, NP], BROAD),
    ("how much stock is there", ["Inventories"], ONLY),
    ("what will revenue be next year?", [], ONLY),
    ("who is the CEO?", [], ONLY),
    ("what was ebitda", [], ONLY),
    ("how many employees do they have", [], ONLY),
    ("what is the share price", [], ONLY),
    ("tell me a joke", [], ONLY),
]

NATURAL_FINAL = [
    ("how much did the business grow", [REV], BROAD),
    ("whats the overall picture here", [REV, NP], BROAD),
    ("are they losing money?", [NP], BROAD),
    ("where does most of the money go?", ["Cost of sales"], BROAD),
    ("what are the main points of this report", [REV, NP], BROAD),
    ("how much has the company borrowed", ["Long-term borrowings", "Short-term borrowings"], BROAD),
    ("does it have enough to cover its bills", [TCA, TCL], BROAD),
    ("what were the biggest changes", [REV], BROAD),
    ("sales vs last year", [REV], ONLY),
    ("did earnings improve?", [NP], BROAD),
    ("profit in 2024", [GP, OP, NP], ONLY),
    (("What was net profit in 2025?", "how about the year before?"), [NP], ONLY),
    (("What was gross profit in 2024?", "what about operating profit?"), [OP], ONLY),
    ("show me the liabilities", ["Trade payables", "Long-term borrowings"], BROAD),
    ("is revenue rising?", [REV], ONLY),
    ("how healthy are the finances", [REV, NP], BROAD),
    ("how much money is in the bank", [CASH], ONLY),
    ("why did sales increase?", [REV], ONLY),
    ("break down the expenses", ["Selling expenses", "Administrative expenses"], BROAD),
    ("how much of the sales is kept as profit", [NP, REV], BROAD),
    ("what are the largest assets", ["Property, plant and equipment"], BROAD),
    ("was 2025 better than 2024?", [REV, NP], BROAD),
    ("how much do customers still have to pay", ["Trade receivables"], ONLY),
    ("what do they own in total", [TA], BROAD),
    ("will profits keep growing?", [], ONLY),
    ("who audited this", [], ONLY),
    ("how much was spent on marketing campaigns abroad", [], ONLY),
    ("what dividend did they pay", [], ONLY),
    ("what is the weather today", [], ONLY),
    ("what is the exchange rate used", [], ONLY),
]
