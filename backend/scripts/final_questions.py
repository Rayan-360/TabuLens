"""The final test of Ask: 100 written questions. Friends' questions can be added from a file (final_test.py).

Written before any of them was asked. They must not be used to improve Ask, and no answer to
them may be looked at before the one run. The real tables come from the 300 held-out FinTabNet
tables that the reading test already used, so the never-read held-out tables stay unused.
Every right answer points at cells of its table: (row, column), counted from 0.
"""

V = lambda r, *cols: ("cells", [(r, c) for c in cols])                 # the numbers in these cells
BOTH = lambda *cells: ("cells", list(cells))                           # several numbers, all needed
CHANGE = lambda r, new, old: ("change", (r, new), (r, old))            # as a percentage or as a difference
MEAN = lambda r, *cols: ("mean", [(r, c) for c in cols])
SHARE = lambda top, bottom, c: ("share", (top, c), (bottom, c))
SAYS = lambda text: ("says", text)                                     # a year, a date, a count or a sum worked out by hand
BROAD = lambda r, c: ("broad", (r, c))                                 # a summary that has at least this number
NOT_THERE = None                                                       # no number may be shown

REAL = {
    "NEE_2015_page_130_table_0": [
        ("What were the audit fees in 2015?", V(1, 1)),
        ("How much did total fees change from 2014 to 2015?", CHANGE(5, 1, 2)),
        ("how much was paid for tax in 2014", V(3, 2)),
        ("What were consulting fees in 2015?", NOT_THERE)],
    "WDC_2014_page_70_table_0": [
        ("What was net income in 2013?", V(2, 2)),
        ("diluted earnings per share in 2014", V(9, 1)),
        ("How many basic shares were outstanding on average in 2012?", V(4, 3))],
    "MKC_2016_page_65_table_0": [
        ("What is the fair value of long-term debt in 2016?", V(3, 2)),
        ("how much long-term debt is on the books in 2015", V(3, 3))],
    "PNR_2017_page_65_table_1": [
        ("What was the ending balance in 2017?", V(5, 1)),
        ("what were the costs incurred in 2016", V(3, 2)),
        ("cash payments 2017", V(4, 1))],
    "TDG_2016_page_114_table_1": [
        ("How much was settled with tax authorities in 2015?", V(5, 2))],
    "VRSN_2009_page_61_table_0": [
        ("interest income and interest expense in 2009", BOTH((3, 1), (4, 1))),
        ("How much did interest income fall between 2007 and 2009?", CHANGE(3, 1, 3)),
        ("What was the gain on selling businesses in 2008?", V(6, 2))],
    "AMZN_2006_page_41_table_0": [
        ("How much was spent on outbound shipping in 2006?", V(5, 1)),
        ("net shipping cost over the last 3 years", V(6, 1, 2, 3)),
        ("shipping revenue as a percent of net sales in 2005", V(12, 2)),
        ("What was free cash flow in 2006?", NOT_THERE)],
    "PPL_2007_page_47_table_0": [
        ("fair value of contracts at the end of 2007", V(6, 1)),
        ("What was the fair value of new contracts in 2006?", V(4, 2))],
    "ADS_2008_page_114_table_0": [
        ("What was adjusted EBITDA in 2008?", V(12, 1)),
        ("average interest expense over the last 3 years", MEAN(6, 1, 2, 3)),
        ("which year had the highest merger and other costs?", SAYS("2007")),
        ("How much has adjusted ebitda grown since 2004?", CHANGE(12, 1, 5)),
        ("stock comp expense 2007", V(4, 2)),
        ("What was revenue in 2008?", NOT_THERE),
        ("income tax and interest expence in 2006", BOTH((5, 3), (6, 3))),
        ("depreciation in 2005", V(10, 4)),
        ("How much tax did they pay in 2008?", V(5, 1)),
        ("What was the loss on selling assets in 2007?", V(8, 2))],
    "NVR_2018_page_61_table_0": [
        ("How many shares are available to issue under the 2018 plan?", V(4, 3)),
        ("how many options are outstanding under the 2010 equity incentive plan", V(2, 2))],
    "PEP_2017_page_119_table_2": [
        ("What was the balance at the end of 2016?", V(4, 2)),
        ("opening balance in 2017", V(1, 1)),
        ("What was the dividend in 2017?", NOT_THERE)],
    "BXP_2002_page_59_table_0": [
        ("How much cash came from operating activities in 2002?", V(3, 1)),
        ("cash used for investing in 2001", V(4, 2))],
    "CHD_2018_page_66_table_0": [
        ("What were net sales in 2018?", V(2, 1)),
        ("What was the gross margin in 2018?", SHARE(4, 2, 1)),
        ("how much did sales grow last year", CHANGE(2, 1, 2)),
        ("whats the net profit for 2017", V(14, 2)),
        ("marketing expenses and SG&A in 2018", BOTH((5, 1), (6, 1))),
        ("How much was income tax in 2016?", V(13, 3)),
        ("How much was spent on research and development in 2018?", NOT_THERE),
        ("dividends per share 2017", V(19, 2)),
        ("average net sales over the last three years", MEAN(2, 1, 2, 3)),
        ("wat was the gros proft in 2017", V(4, 2)),
        ("What are the total assets?", NOT_THERE),
        ("Is the company profitable?", BROAD(14, 1)),
        ("how much did they sell in 2016", V(2, 3)),
        ("What did they earn per share in 2018, diluted?", V(18, 1)),
        ("interest paid in 2017", V(11, 2)),
        ("Which year had the lowest net income?", SAYS("2016")),
        ("how much is cost of sales as a percentage of sales in 2018", SHARE(3, 2, 1))],
    "ISRG_2007_page_40_table_0": [
        ("What was the lowest price in the second quarter of 2006?", V(3, 4))],
    "AKAM_2010_page_46_table_1": [
        ("highest share price in the fourth quarter of 2010", V(5, 1))],
    "CINF_2009_page_38_table_0": [
        ("five-year average value creation ratio as of december 2009", V(2, 3))],
    "JNPR_2015_page_116_table_0": [
        ("What was the highest price in the third quarter of 2015?", V(4, 1))],
    "ZBRA_2014_page_50_table_0": [
        ("How much were long-term investments in 2014?", V(3, 1)),
        ("What were deposits in 2013?", V(8, 2)),
        ("How much did the total grow?", CHANGE(9, 1, 2))],
    "TEL_2014_page_52_table_0": [
        ("What was the operating margin in 2013?", V(5, 2)),
        ("operating income 2014", V(4, 1))],
    "TSN_2011_page_22_table_0": [
        ("What was total interest expense in 2009?", V(5, 3)),
        ("how much did they lose on notes repurchased in 2010", V(3, 2))],
    "PKI_2014_page_92_table_0": [
        ("How many diluted shares were there in 2013?", V(6, 2))],
    "IT_2006_page_47_table_0": [
        ("furniture and equipment in 2006", V(3, 2)),
        ("How much accumulated depreciation is there in 2005?", V(6, 3))],
    "ROK_2010_page_49_table_0": [
        ("operating cash flow in 2010", V(3, 1)),
        ("cash used for financing in 2008", V(5, 3))],
}


def _invoice(items, tax, total, extras=()):
    return {"kind": "invoice", "line_items": [{"description": d, "qty": q, "unit_price": p, "line_total": round(q * p, 2)} for d, q, p in items],
            "subtotal": round(sum(q * p for _, q, p in items), 2), "tax": tax, "grand_total": total,
            "extras": [{"label": n, "amount": a} for n, a in extras]}


BUILDING = _invoice([("Cement bags 50kg", 40, 7.5), ("Steel rods 12mm", 25, 12.4), ("Paint bucket white", 6, 38.0)], 167.6, 1050.6, [("Shipping", 45.0)])
DESIGN = _invoice([("Website design", 1, 1200.0), ("Hosting, per month", 12, 15.0), ("Logo revisions", 3, 60.0)], 126.36, 1530.36, [("Discount", 156.0)])
ACCOUNT = {"kind": "generic", "cells": [
    ["Date", "Description", "Debit", "Credit", "Balance"],
    ["01 Apr 2026", "Balance brought forward", "", "", "2,150.00"],
    ["02 Apr 2026", "Netflix", "649.00", "", "1,501.00"],
    ["03 Apr 2026", "Swiggy", "420.50", "", "1,080.50"],
    ["05 Apr 2026", "Salary Infotech Ltd", "", "45,000.00", "46,080.50"],
    ["07 Apr 2026", "House rent", "15,000.00", "", "31,080.50"],
    ["11 Apr 2026", "Swiggy", "310.00", "", "30,770.50"],
    ["15 Apr 2026", "Amazon", "2,199.00", "", "28,571.50"],
    ["18 Apr 2026", "Refund Amazon", "", "499.00", "29,070.50"],
    ["22 Apr 2026", "Electricity board", "1,240.75", "", "27,829.75"],
    ["28 Apr 2026", "ATM cash", "3,000.00", "", "24,829.75"]]}

MADE_UP = {
    "building supplies invoice": (BUILDING, [
        ("How much do I owe?", SAYS("1050.60")),
        ("how many bags of cement did we buy", SAYS("40")),
        ("What did the steel rods cost in total?", SAYS("310")),
        ("how much was the vat", SAYS("167.60")),
        ("What was charged for shipping?", SAYS("45")),
        ("price of one paint bucket", SAYS("38")),
        ("how much did the tiles cost", NOT_THERE),
        ("how many steel rods", SAYS("25")),
        ("what is the unit price of cement", SAYS("7.5"))]),
    "design invoice": (DESIGN, [
        ("How much did I save with the discount?", SAYS("156")),
        ("What was the most expensive thing on the bill?", SAYS("1200")),
        ("hosting and logo revisions", SAYS("180; 180")),
        ("what is the sub total", SAYS("1560")),
        ("what's the final amount to pay", SAYS("1530.36")),
        ("How many months of hosting am I paying for?", SAYS("12"))]),
    "bank statement": (ACCOUNT, [
        ("How much did I spend on Swiggy?", SAYS("730.50")),
        ("What was my largest expense this month?", SAYS("15000")),
        ("When did my salary come in?", SAYS("05 Apr 2026")),
        ("How much money was left at the end?", SAYS("24829.75")),
        ("how many times did i order from swiggy", SAYS("2")),
        ("How much did I spend in the first week of April?", SAYS("16069.50")),
        ("How much was my phone bill?", NOT_THERE),
        ("How much did amazon refund me?", SAYS("499")),
        ("rent and electricity", SAYS("15000; 1240.75")),
        ("How much did I pay for electricity?", SAYS("1240.75")),
        ("how much cash did i take out", SAYS("3000")),
        ("When did I pay rent?", SAYS("07 Apr 2026")),
        ("What did I spend on petrol?", NOT_THERE)]),
}

# What friends look at when they write their questions (final_test.py --sheet).
SHEET = ["CHD_2018_page_66_table_0", "ADS_2008_page_114_table_0", "building supplies invoice", "design invoice", "bank statement"]
