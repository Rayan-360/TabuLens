"""Practice questions for Ask on real FinTabNet DEV tables. Use them as often as needed.

FIX is for finding causes: look at its misses. ASIDE is on other tables, and only its totals
may be looked at: it says whether a fix also helps questions it was not made for.

    python scripts/practice_questions.py [--aside]
"""

from __future__ import annotations

import sys
from collections import Counter

from final_questions import BOTH, BROAD, CHANGE, MEAN, NOT_THERE, SAYS, SHARE, V

FIX = {
    "VRSN_2009_page_40_table_0": [
        ("What was the highest share price in the third quarter of 2008?", V(11, 1)),
        ("lowest price in q4 2009", V(5, 2)),
        ("How low did the stock go in the second quarter of 2009?", V(7, 2)),
        ("stock price high first quarter 2008", V(13, 1)),
        ("What was the dividend per share in 2009?", NOT_THERE)],
    "UNM_2012_page_72_table_0": [
        ("What is the fair value of the Italian bonds?", V(3, 1)),
        ("amortized cost of Spain", V(5, 2)),
        ("What is the total fair value?", V(6, 1)),
        ("how much is invested in Germany", NOT_THERE)],
    "LH_2013_page_39_table_2": [
        ("What were total assets in 2013?", V(3, 1)),
        ("partners equity 2012", V(7, 2)),
        ("How much do they owe in total in 2013?", V(6, 1)),
        ("current ratio in 2013", ("times", (1, 1), (4, 1))),
        ("What were current liabilities at the end of 2012?", V(4, 2))],
    "TDG_2006_page_27_table_0": [
        ("What was the highest price in the quarter ended July 1, 2006?", V(2, 1)),
        ("lowest stock price for the quarter ended september 30 2006", V(3, 2))],
    "ATO_2019_page_20_table_0": [
        ("What was the total other rate activity in 2018?", V(6, 3)),
        ("How much did operating income increase from the 2017 rate activity?", V(9, 3))],
    "ADS_2007_page_123_table_1": [
        ("What were net charge-offs in 2006?", V(4, 2)),
        ("average managed receivables 2007", V(3, 1)),
        ("What percentage of managed receivables was charged off in 2005?", V(5, 3)),
        ("How much did net charge-offs grow in 2007?", CHANGE(4, 1, 2))],
    "OXY_2017_page_35_table_1": [
        ("How much was spent on exploration in 2017?", V(6, 1)),
        ("What was SG&A in 2016?", V(2, 2)),
        ("depreciation in 2015", V(3, 3)),
        ("How much was written off as impairments in 2015?", V(4, 3)),
        ("interest expense 2017", V(7, 1)),
        ("average cost of sales over the last three years", MEAN(1, 1, 2, 3)),
        ("Which year had the lowest exploration expense?", SAYS("2015")),
        ("What was net income in 2017?", NOT_THERE)],
    "KEY_2015_page_213_table_0": [
        ("What was the net pension cost in 2015?", V(5, 1)),
        ("expected return on plan assets 2014", V(2, 2)),
        ("What was the interest cost in 2013?", V(1, 3)),
        ("settlement loss in 2013", V(4, 3)),
        ("total recognized in comprehensive income in 2014", V(9, 2))],
    "DOV_2012_page_19_table_0": [
        ("What share of revenue came from energy in 2012?", V(3, 1)),
        ("energy segment earnings 2011", V(3, 5)),
        ("What percentage of segment earnings came from engineered systems in 2010?", V(4, 6)),
        ("revenue from printing in 2010", V(5, 3))],
    "HAL_2007_page_67_table_0": [
        ("What was revenue in 2006?", V(2, 2)),
        ("how much did revenue drop in 2007", CHANGE(2, 1, 2)),
        ("operating margin 2005", SHARE(3, 2, 3)),
        ("profit in 2006", V(4, 2)),
        ("What were operating income and net income in 2007?", BOTH((3, 1), (4, 1)))],
    "DGX_2012_page_115_table_0": [
        ("What was the loss from discontinued operations before taxes in 2012?", V(2, 1)),
        ("income tax expense 2012", V(3, 1)),
        ("net revenue in 2011", V(1, 2)),
        ("What was the income from discontinued operations after tax in 2010?", V(4, 3))],
    "IT_2009_page_111_table_1": [
        ("What was the balance at the start of 2009?", V(1, 1)),
        ("closing balance 2009", V(8, 1)),
        ("balance at the end of 2008", V(8, 2)),
        ("How much was settled in 2008?", V(6, 2)),
        ("What was the effect of exchange rates in 2009?", V(7, 1)),
        ("additions for prior years 2008", V(3, 2))],
    "PKI_2008_page_120_table_0": [
        ("What was the balance at December 31, 2006?", V(6, 1)),
        ("balance at the end of 2008", V(16, 1)),
        ("What was the warranty balance on January 1, 2006?", V(1, 1))],
    "AKAM_2007_page_98_table_0": [
        ("How much income came from outside the US in 2007?", V(3, 1)),
        ("domestic income in 2005", V(2, 3)),
        ("income before taxes 2006", V(4, 2)),
        ("foreign income over the last 3 years", V(3, 1, 2, 3))],
    "WU_2009_page_125_table_0": [
        ("How much is hedged in Canadian dollars?", V(5, 1)),
        ("What are the yen contracts worth?", NOT_THERE)],
    "ZBRA_2008_page_55_table_0": [
        ("What is the amount for customer relationships?", V(2, 1)),
        ("What is the useful life of the backlog?", SAYS("1 year")),
        ("how much is developed technology worth", V(1, 1))],
    "PPL_2015_page_141_table_0": [
        ("What percentage of plan assets was in debt securities in 2014?", V(4, 2)),
        ("What is the target allocation for US equity securities?", V(3, 3)),
        ("cash percentage in 2015", V(5, 1))],
    "MKC_2012_page_60_table_1": [
        ("What was the value of private equity funds at the end of the year?", V(2, 5)),
        ("hedge funds at the beginning of the year", V(1, 1)),
        ("total unrealized gains", V(3, 3))],
    "SBAC_2006_page_44_table_0": [
        ("What are the total operating lease obligations?", V(3, 1)),
        ("How much interest is due in less than 1 year?", V(2, 2)),
        ("operating leases due after more than 5 years", V(3, 5)),
        ("How much long-term debt is due in 4-5 years?", V(1, 4))],
    "CHD_2007_page_76_table_0": [
        ("What was the effective tax rate in 2007?", V(15, 1)),
        ("R&D credit in 2006", V(3, 2)),
        ("How much was the recorded tax expense in 2005?", V(14, 3)),
        ("state income tax 2007", V(4, 1)),
        ("Did the effective tax rate go up from 2006 to 2007?", CHANGE(15, 1, 2))],
    "JNPR_2007_page_103_table_0": [
        ("What was the gross margin in 2007?", V(5, 1)),
        ("diluted EPS in 2005", V(14, 3)),
        ("What was the net loss in 2006?", V(11, 2)),
        ("basic earnings per share 2007", V(13, 1)),
        ("How many diluted shares were used in 2004?", V(17, 4)),
        ("How much did net revenues grow from 2003 to 2007?", CHANGE(3, 1, 5)),
        ("cost of revenue 2006", V(4, 2)),
        ("operating expenses and operating income in 2005", BOTH((6, 3), (7, 3))),
        ("How much tax did they pay in 2006?", V(10, 2)),
        ("Did they make money in 2006?", BROAD(11, 2)),
        ("What were total liabilities in 2007?", NOT_THERE),
        ("whats the reveune in 2007", V(3, 1))],
    "PEP_2015_page_51_table_1": [
        ("What was net revenue in 2015?", V(1, 1)),
        ("How much does PepsiCo owe long term in 2014?", V(7, 2)),
        ("dividends per share in 2013", V(5, 3)),
        ("net income 2012", V(2, 4)),
        ("basic EPS 2015", V(3, 1)),
        ("diluted earnings per share 2011", V(4, 5)),
        ("ROIC in 2013", V(8, 3)),
        ("What was the net profit margin in 2015?", SHARE(2, 1, 1)),
        ("which year had the highest revenue", SAYS("2014")),
        ("total assets and long-term debt in 2015", BOTH((6, 1), (7, 1))),
        ("How many employees does it have?", NOT_THERE)],
    "CINF_2012_page_25_table_0": [
        ("What share of Cincinnati Financial's portfolio was in energy in 2012?", V(7, 1)),
        ("S&P 500 weighting for healthcare in 2011", V(6, 4)),
        ("utilities percentage for cincinnati financial in 2011", V(12, 3))],
    "SYK_2014_page_9_table_0": [
        ("What was the dividend per share in the quarter ended Dec 31?", V(1, 4)),
        ("highest stock price in the quarter ended Jun 30", V(3, 2)),
        ("What was the low in the first quarter?", V(4, 1))],
}

# These were kept aside in the first round (28, then 38 of 52 right before anyone looked at a miss).
FIX.update({
    "NEE_2015_page_11_table_0": [
        ("What is the capacity of Turkey Point Unit 3?", V(3, 1)),
        ("When does the license for St. Lucie Unit No. 2 expire?", SAYS("2043"))],
    "TSN_2011_page_49_table_1": [
        ("How much are trademarks worth in 2011?", V(2, 1)),
        ("accumulated amortization 2010", V(5, 2)),
        ("What were total intangible assets in 2011?", V(6, 1)),
        ("goodwill in 2011", NOT_THERE)],
    "ISRG_2007_page_106_table_0": [
        ("How much was paid to the auditors in total in 2007?", V(6, 1)),
        ("audit fees 2006", V(2, 2)),
        ("tax fees and audit-related fees in 2007", BOTH((4, 1), (3, 1)))],
    "URI_2014_page_56_table_0": [
        ("What was the pre-tax income in 2014?", V(2, 1)),
        ("effective tax rate in 2012", V(4, 3)),
        ("how much income tax in 2013", V(3, 2))],
    "WDC_2009_page_84_table_0": [
        ("How much goodwill was recorded?", V(4, 1)),
        ("What was the total purchase price?", V(5, 1))],
    "PNR_2016_page_88_table_1": [
        ("What were the identifiable assets of Technical Solutions in 2016?", V(4, 1)),
        ("water quality systems depreciation 2015", V(2, 5)),
        ("consolidated depreciation in 2014", V(6, 6))],
    "AMZN_2003_page_69_table_0": [
        ("What was total long-term debt in 2003?", V(12, 1)),
        ("capital lease obligations 2002", V(7, 2)),
        ("How much did long-term debt fall in 2003?", CHANGE(12, 1, 2))],
    "ROK_2009_page_99_table_0": [
        ("What were sales in Canada in 2009?", V(3, 1)),
        ("property in the united states in 2008", V(2, 5)),
        ("total sales 2007", V(7, 3)),
        ("sales in Asia 2008", V(5, 2))],
    "TMO_2008_page_78_table_0": [
        ("How much cash did they have at the end of 2008?", V(12, 1)),
        ("share buybacks in 2007", V(5, 2)),
        ("cash at the beginning of 2006", V(11, 3)),
        ("net cash used in financing 2008", V(8, 1)),
        ("How much debt was repaid in 2006?", V(3, 3))],
    "WAB_2012_page_79_table_0": [
        ("What was the effective tax rate in 2012?", V(9, 1)),
        ("state taxes 2010", V(3, 3))],
    "HOG_2013_page_94_table_0": [
        ("expected dividend yield in 2012", V(4, 2)),
        ("What was the average volatility in 2011?", V(3, 3))],
    "KSU_2006_page_96_table_1": [
        ("What were the total assets acquired?", V(3, 1)),
        ("current liabilities", V(4, 1))],
    "VRSK_2013_page_125_table_0": [
        ("How much are the operating lease payments in 2016?", V(3, 1)),
        ("capital leases 2014", V(1, 2)),
        ("present value of capital lease payments", V(9, 2))],
    "PHM_2014_page_61_table_0": [
        ("How much raw land did they have in 2014?", V(3, 1)),
        ("homes under construction 2013", V(1, 2))],
    "NVR_2017_page_12_table_0": [
        ("What was the highest price in the fourth quarter of 2017?", V(3, 1)),
        ("lowest share price in q2 2016", V(10, 2))],
    "MPC_2018_page_185_table_0": [
        ("How much restricted cash is there in 2018?", V(2, 1)),
        ("cash and cash equivalents 2017", V(1, 2))],
    "NFLX_2015_page_23_table_0": [
        ("What was the free cash flow in 2013?", V(4, 3)),
        ("operating cash flow 2011", V(3, 5)),
        ("What was the revenue in 2015?", NOT_THERE)],
    "FMC_2006_page_91_table_0": [
        ("What are total assets after applying statement 158?", V(3, 3)),
        ("shareholders equity before application of statement 158", V(8, 1))],
    "TEL_2009_page_33_table_0": [
        ("What was the operating margin in 2008?", V(5, 2)),
        ("How much did net sales fall in 2009?", CHANGE(3, 1, 2)),
        ("operating profit 2007", V(4, 3))],
})

# Kept aside in the second round (39 of 53 right before anyone looked; the version before it had 33).
FIX.update({
    "URI_2017_page_50_table_0": [
        ("What was the total equipment rentals gross profit in 2017?", V(2, 3)),
        ("gross margin on general rentals in 2016", V(6, 1)),
        ("trench gross profit 2015", V(8, 2)),
        ("How much was net income in 2017?", NOT_THERE)],
    "KMB_2005_page_78_table_0": [
        ("How much is due in 2008?", V(4, 1)),
        ("What are the total future minimum obligations?", V(8, 1))],
    "KEY_2013_page_207_table_0": [
        ("What was the discount rate in 2012?", V(1, 2)),
        ("expected return on plan assets 2011", V(3, 3))],
    "MKC_2017_page_51_table_0": [
        ("How much are the standby letters of credit in total?", V(2, 1)),
        ("guarantees due in less than 1 year", V(1, 2)),
        ("total commercial commitments", V(3, 1))],
    "WU_2011_page_130_table_0": [
        ("What was the private equity balance at December 31, 2010?", V(6, 2)),
        ("royalty rights balance at the end of 2011", V(11, 1)),
        ("total balance on January 1 2010", V(1, 3))],
    "PXD_2005_page_109_table_0": [
        ("net deferred hedge losses in 2007", V(3, 2))],
    "KSU_2006_page_97_table_0": [
        ("What were the pro forma revenues?", V(1, 4)),
        ("pro forma diluted loss per share", V(6, 4)),
        ("What was the pro forma net loss?", V(2, 4))],
    "NFLX_2005_page_49_table_0": [
        ("How much was spent on marketing in 2005?", V(3, 5)),
        ("subscriber acquisition cost 2004", V(7, 3)),
        ("How many subscribers were added in 2003?", V(6, 1)),
        ("How much did marketing grow in 2005?", CHANGE(3, 5, 3))],
    "PKI_2008_page_98_table_0": [
        ("What was the severance balance at December 28, 2008?", V(5, 2)),
        ("total provision", V(3, 4)),
        ("What was the headcount provision?", V(3, 1))],
    "NEE_2009_page_78_table_0": [
        ("What was the total for pension benefits in 2009?", V(9, 1)),
        ("prior service cost for pension benefits in 2008", V(3, 2))],
    "ATO_2017_page_75_table_0": [
        ("What was the total balance at September 30, 2016?", V(6, 4)),
        ("available for sale securities at september 30 2015", V(2, 1))],
    "HOG_2016_page_17_table_0": [
        ("How big is the museum?", V(2, 2)),
        ("square feet of the facility in York", V(6, 2)),
        ("Is the Singapore office owned or leased?", SAYS("Lease expiring 2020"))],
    "PHM_2018_page_78_table_0": [
        ("What were the liabilities at the end of 2018?", V(4, 1)),
        ("payments in 2016", V(3, 3)),
        ("opening liabilities 2017", V(1, 2)),
        ("reserves provided 2018", V(2, 1))],
    "ISRG_2018_page_46_table_0": [
        ("What is the weighted average exercise price of all outstanding options?", V(3, 2)),
        ("How many securities remain available for future issuance?", V(3, 3))],
    "HOG_2005_page_59_table_0": [
        ("What was the prepayment speed in 2004?", V(1, 2)),
        ("expected credit losses 2005", V(3, 1))],
    "HAL_2009_page_99_table_1": [
        ("What is the total fair value of plan assets?", V(8, 4)),
        ("How much is in corporate bonds?", V(5, 4)),
        ("government bonds total", V(4, 4))],
    "DGX_2005_page_105_table_0": [
        ("What are the lease payments for 2008?", V(2, 1)),
        ("net minimum lease payments", V(8, 1))],
    "HAL_2016_page_77_table_0": [
        ("What was stock-based compensation in 2015?", V(2, 2)),
        ("tax benefit 2016", V(3, 1)),
        ("stock-based compensation net of tax in 2014", V(4, 3)),
        ("average stock-based compensation cost over the last 3 years", MEAN(2, 1, 2, 3))],
    "PEP_2018_page_113_table_0": [
        ("How many options were granted?", V(2, 1)),
        ("average exercise price of forfeited options", V(4, 2)),
        ("options outstanding at December 29, 2018", V(5, 1)),
        ("What was the intrinsic value of exercisable options?", V(6, 4))],
})

# Third round: 45 of 50 right before anyone looked (32 for the version before). One miss was fixed since,
# so write new questions before quoting this group again.
ASIDE = {
    "KEY_2015_page_81_table_0": [
        ("How much GNMA was there in 2015?", V(3, 1)),
        ("total for 2014", V(4, 2))],
    "MKC_2012_page_32_table_0": [
        ("What was the operating income margin in 2012?", V(4, 1)),
        ("net sales 2011", V(1, 2)),
        ("How much did operating income go up in 2012?", CHANGE(3, 1, 2)),
        ("What was the net income in 2012?", NOT_THERE)],
    "NSC_2012_page_76_table_0": [
        ("How many stock options were exercised?", V(3, 1)),
        ("exercise price of the options granted", V(2, 2)),
        ("options outstanding at the end of 2012", V(5, 1))],
    "MPC_2012_page_122_table_0": [
        ("What were Speedway's total revenues?", V(8, 2)),
        ("income from operations for refining and marketing", V(9, 1)),
        ("total capital expenditures", V(12, 4)),
        ("pipeline depreciation", V(11, 3))],
    "ATO_2018_page_66_table_0": [
        ("How much long-term debt was there in 2018?", V(4, 1)),
        ("shareholders equity 2017", V(5, 3)),
        ("What percentage of capitalization was short-term debt in 2018?", V(3, 2))],
    "TMO_2015_page_71_table_0": [
        ("What was the net value of customer relationships in 2015?", V(3, 3)),
        ("accumulated amortization of product technology 2014", V(4, 5)),
        ("What was goodwill in 2015?", NOT_THERE)],
    "PEP_2005_page_46_table_0": [
        ("What was operating profit in 2004?", V(3, 2)),
        ("revenue in 2003", V(2, 3)),
        ("operating margin 2005", SHARE(3, 2, 1))],
    "EXPE_2008_page_41_table_1": [
        ("What was the highest price in the fourth quarter of 2007?", V(2, 1)),
        ("lowest price q3 2007", V(3, 2))],
    "ROK_2007_page_63_table_0": [
        ("How many diluted shares were outstanding in 2007?", V(6, 1)),
        ("effect of stock options 2005", V(4, 3))],
    "TEL_2011_page_22_table_0": [
        ("What share of sales came from transportation solutions in 2010?", V(2, 2)),
        ("network solutions 2009", V(4, 3))],
    "AKAM_2008_page_70_table_1": [
        ("What is the useful life of the trademarks?", V(3, 2)),
        ("How much are the customer relationships worth?", V(2, 1)),
        ("total amount", V(4, 1))],
    "VRSN_2006_page_216_table_0": [
        ("How much is due in 2009?", V(3, 1)),
        ("amount after 2011", V(6, 1))],
    "PNR_2017_page_82_table_0": [
        ("How many shares vested?", V(3, 1)),
        ("fair value of forfeited shares", V(4, 2))],
    "AMZN_2003_page_67_table_0": [
        ("What were net fixed assets in 2003?", V(14, 1)),
        ("total accumulated depreciation 2002", V(13, 2)),
        ("accumulated depreciation on technology infrastructure in 2003", V(10, 1))],
    "IT_2007_page_111_table_0": [
        ("What was the effective tax rate in 2006?", V(13, 2)),
        ("statutory rate 2005", V(1, 3)),
        ("foreign tax credits in 2007", V(9, 1))],
    "NVR_2012_page_29_table_1": [
        ("What were total impairments in 2010?", V(7, 3)),
        ("impairments in the mid atlantic in 2011", V(3, 2))],
    "WU_2011_page_127_table_0": [
        ("What was the interest cost in 2010?", V(2, 2)),
        ("net benefit cost 2009", V(5, 3))],
    "BXP_2005_page_77_table_1": [
        ("How much cash came from operations in 2005?", V(3, 1)),
        ("cash used in financing in 2004", V(5, 2))],
    "FMC_2002_page_65_table_0": [
        ("diluted shares in 2001", V(4, 2))],
    "TDG_2019_page_106_table_0": [
        ("What were inventories on October 1, 2018?", V(3, 3)),
        ("adjustment to deferred income taxes", V(5, 2))],
}


def main() -> None:
    from final_test import cells_of, grade, main_values  # also sets sys.path
    from app.core import ask, search
    aside = "--aside" in sys.argv
    ask.topic_ollama("warm up")
    totals = Counter()
    for d, questions in (ASIDE if aside else FIX).items():
        table = cells_of(d)
        tables = [search._table(d, table)]
        for q, spec in questions:
            r = ask.answer(q, lambda: tables)
            g = grade(r, spec, table["cells"])
            totals[g] += 1
            if not aside and not g.startswith("right"):
                near = [f"{f['label'][:40]} / {f['column']}" for f in r["related"][:2]]
                print(f"{g} | {d[:12]} | {q} | {main_values(r)[:4]} | {r['message'][:110]} | near: {near}")
    n = sum(totals.values())
    print(f"{totals['right'] + totals['right, marked possible']} right of {n}", dict(totals))


if __name__ == "__main__":
    main()
