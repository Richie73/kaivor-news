"""FP179 Investing store.

Create-on-first-use Supabase tables, RLS on, no policies (the
cis/selling/genretube pattern). Research and manual tracking only:
no prices are fetched, no trades are placed, and scorecard ratings
are never combined into a recommendation.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import base64
import hashlib
import hmac
import json
import os
from contextlib import contextmanager
from typing import Iterator

STAGES = ("idea", "researching", "watching", "parked")
RATINGS = ("", "strong", "mixed", "concern")
CHECK_KEYS = (
    "sells",
    "growth",
    "cash",
    "debt",
    "priced_in",
    "kill_risk",
    "sell_reason",
)
# FP195: plain-English questions (Richie, 28 Dec 2026: "I don't
# understand it"). Same check keys, so saved ratings/notes carry over.
CHECK_LABELS = {
    "sells": "Does it sell something real?",
    "growth": "Is it growing?",
    "cash": "Does it make real cash?",
    "debt": "Too much debt?",
    "priced_in": "Is it already expensive?",
    "kill_risk": "What could kill it?",
    "sell_reason": "Why would I sell?",
}
RATING_WORDS = {"strong": "Strong", "mixed": "OK",
                "concern": "Weak", "": "Not checked yet"}

_NEXT = (
    "Check Trading 212 ISA availability, then work through the "
    "seven scorecard checks."
)

# Richie's 24 Dec 2026 hunting grounds: tech, AI and precious
# metals, best-known companies regardless of country. Research
# candidates only — seeding a name here is not a recommendation.
SEED_COMPANIES = [
    ("Nvidia", "NVDA", "Tech / AI hunting ground",
     "AI chips / GPUs. US."),
    ("Broadcom", "AVGO", "Tech / AI hunting ground",
     "Custom AI chips and networking. US."),
    ("TSMC", "TSM", "Tech / AI hunting ground",
     "Contract chip manufacturing. Taiwan. Extra check: "
     "geopolitical risk."),
    ("ASML", "ASML", "Tech / AI hunting ground",
     "Chipmaking equipment / EUV lithography. Netherlands. "
     "Extra check: listing and currency."),
    ("Samsung Electronics", "005930", "Tech / AI hunting ground",
     "Memory chips, phones and electronics. South Korea. Extra "
     "check first: whether an ISA-eligible line exists in "
     "Trading 212."),
    ("Microsoft", "MSFT", "Tech / AI hunting ground",
     "Cloud and AI software. US."),
    ("Alphabet", "GOOGL", "Tech / AI hunting ground",
     "Cloud, AI models and advertising. US. Extra check: "
     "regulation risk."),
    ("Amazon", "AMZN", "Tech / AI hunting ground",
     "Cloud, AI and retail. US."),
    ("Micron", "MU", "Tech / AI hunting ground",
     "AI memory / HBM. US. Extra check: memory cycle."),
    ("Newmont", "NEM", "Precious metals hunting ground",
     "Gold miner. US."),
    ("Agnico Eagle Mines", "AEM", "Precious metals hunting ground",
     "Gold miner. Canada."),
    ("Wheaton Precious Metals", "WPM",
     "Precious metals hunting ground",
     "Precious-metals streaming company, not a miner. Canada."),
    ("Franco-Nevada", "FNV", "Precious metals hunting ground",
     "Royalty company, not a miner. Canada."),
    ("Barrick Mining", "B", "Precious metals hunting ground",
     "Gold miner. Canada. Extra check: country risk."),
    ("Pan American Silver", "PAAS",
     "Precious metals hunting ground",
     "Silver and gold miner. Canada. Extra check: country risk."),
    # FP200 (28 Dec 2026): wider chart/watchlist universe at
    # Richie's "Not many companies in the chart section". Ideas
    # only, not in the pie, no scorecard invented; every symbol
    # verified returning Yahoo data 28 Dec 2026.
    ("Synopsys", "SNPS", "Tech / AI hunting ground",
     "Chip-design software. US."),
    ("AMD", "AMD", "Tech / AI hunting ground",
     "AI and PC chips, Nvidia's main rival. US."),
    ("Meta", "META", "Tech / AI hunting ground",
     "Facebook, Instagram, WhatsApp and AI. US."),
    ("Apple", "AAPL", "Tech / AI hunting ground",
     "iPhone and services. US."),
    ("Oracle", "ORCL", "Tech / AI hunting ground",
     "Databases and cloud for big firms. US."),
    ("Palantir", "PLTR", "Tech / AI hunting ground",
     "Data and AI software for governments and firms. US. "
     "Extra check: very expensive valuation."),
    ("Applied Materials", "AMAT", "Tech / AI hunting ground",
     "Chipmaking machines. US."),
    ("Lam Research", "LRCX", "Tech / AI hunting ground",
     "Chipmaking machines. US."),
    ("Barrick Gold (GOLD)", "GOLD",
     "Precious metals hunting ground",
     "Gold miner (separate listing from B). Canada."),
    ("Kinross Gold", "KGC", "Precious metals hunting ground",
     "Gold miner. Canada."),
    ("AngloGold Ashanti", "AU",
     "Precious metals hunting ground",
     "Gold miner. South Africa / US listing."),
    ("Hecla Mining", "HL", "Precious metals hunting ground",
     "Silver and gold miner. US."),
    ("Berkshire Hathaway", "BRK.B", "Best companies hunting ground",
     "Buffett's holding company: insurance, rail, energy. US."),
    ("Costco", "COST", "Best companies hunting ground",
     "Members-only warehouse shops. US."),
    ("Eli Lilly", "LLY", "Best companies hunting ground",
     "Weight-loss and diabetes drugs. US."),
    ("Visa", "V", "Best companies hunting ground",
     "Card payment network. US."),
    # FP201 (28 Dec 2026): SpaceX floated 12 Jun 2026 on
    # Nasdaq as SPCX; Richie searched the name. Idea only,
    # not in the pie; Yahoo SPCX verified 28 Dec ($155.15
    # close 24 Dec).
    ("SpaceX", "SPCX", "Tech / AI hunting ground",
     "Rockets and Starlink. US, floated Jun 2026. Extra "
     "check: new listing, volatile."),
]

DEFAULT_SETTINGS = {
    "weekly": 25.0,
    "contribution_amount": 25.0,
    "contribution_frequency": "most_weeks",
    "years": 20,
    "holdings_count": 7,
    "custom_return_pct": 6.0,
    "price_alerts": False,
    "price_alert_pct": 3.0,
}

# FP203 (28 Dec 2026): Richie approved adding MP Materials to
# the watchlist after the Trump/China chip-bill rare-earths
# headline (synced from his Muse Space Investment Tool). Idea
# stage, empty scorecard, NOT in the pie. One-time insert-only
# sync on first authenticated access; if MP already exists
# (e.g. he added it himself via search), only empty/default
# fields are gap-filled and his edits win. Yahoo symbol MP
# verified returning data 28 Dec 2026 ($42.25 close).
FP203_SYNC_KEY = "fp203-mp-materials-2026-12-28"
FP203_COMPANY = {
    "name": "MP Materials",
    "ticker": "MP",
    "stage": "idea",
    "source": "Rare earths headline 28 Dec 2026",
    "next_question": "Check Trading 212 ISA availability, then "
    "scorecard: magnet ramp, Pentagon price floor, cash burn, "
    "valuation after headline spike.",
    "notes": "Research candidate only, not a recommendation. "
    "Rare-earth mine-to-magnet (Mountain Pass, California; "
    "magnets Texas). Q3 2026 revenue $147.7m +176% YoY, still "
    "net loss $20.7m, cash $1.34bn vs debt $936m. Added 28 Dec "
    "2026 after Trump/China chip-bill headline; outside "
    "original hunting grounds, politics-driven.",
}


def plan_fp203_sync(existing):
    """FP203 plan: None existing -> insert exact row. Existing
    row dict -> only fields still empty or at generic defaults
    (his edits win); {} means nothing to change."""
    if existing is None:
        return dict(FP203_COMPANY)
    defaults = {
        "source": ("", "Added by search", "Search"),
        "next_question": ("", _NEXT),
        "notes": ("",),
    }
    plan = {}
    for field, empty_values in defaults.items():
        if (existing.get(field) or "") in empty_values:
            plan[field] = FP203_COMPANY[field]
    return plan


# FP204 (28 Dec 2026): Richie asked to update Investing to
# reflect his actual current stocks (Trading 212 screenshot
# 16:23 that day). £25 deposited, £25 invested, £0 cash left,
# 9 holdings: £20 tech + £3 AEM / £2 WPM metals counterweight
# (80/20). One-time insert-only sync on first authenticated
# access; a holding he already entered himself (matched by
# ticker or name) is never duplicated or overwritten. Values
# are the screenshot figures, dated in the notes; owning a
# name is a fact, not a recommendation, and no sell-reason is
# synced for anyone.
FP204_SYNC_KEY = "fp204-actual-holdings-2026-12-28"
_FP204_NOTE = ("Bought in Trading 212 stocks & shares ISA; "
               "figure from Richie's screenshot 28 Dec 2026.")
FP204_HOLDINGS = [
    {"name": "SpaceX", "ticker": "SPCX", "paid_in": 3.39,
     "current_value": 3.40,
     "notes": _FP204_NOTE + " +£0.01 (+0.29%) then."},
    {"name": "Nvidia", "ticker": "NVDA", "paid_in": 3.20,
     "current_value": 3.20, "notes": _FP204_NOTE},
    {"name": "Agnico Eagle Mines", "ticker": "AEM",
     "paid_in": 3.00, "current_value": 3.00,
     "notes": _FP204_NOTE + " Metals counterweight."},
    {"name": "Alphabet (Class A)", "ticker": "GOOGL",
     "paid_in": 3.00, "current_value": 3.00,
     "notes": _FP204_NOTE},
    {"name": "Apple", "ticker": "AAPL", "paid_in": 3.00,
     "current_value": 3.00, "notes": _FP204_NOTE},
    {"name": "Meta Platforms", "ticker": "META",
     "paid_in": 2.80, "current_value": 2.80,
     "notes": _FP204_NOTE},
    {"name": "Amazon", "ticker": "AMZN", "paid_in": 2.60,
     "current_value": 2.60, "notes": _FP204_NOTE},
    {"name": "Microsoft", "ticker": "MSFT", "paid_in": 2.00,
     "current_value": 2.00, "notes": _FP204_NOTE},
    {"name": "Wheaton Precious Metals", "ticker": "WPM",
     "paid_in": 2.00, "current_value": 2.00,
     "notes": _FP204_NOTE + " Metals counterweight."},
]


def plan_fp204_holdings_sync(existing):
    """Holdings FP204 may insert: those not already present,
    matched by ticker (case-insensitive) or exact name, so a
    manually entered holding is never duplicated/overwritten."""
    have_tickers = {(h.get("ticker") or "").strip().upper()
                    for h in existing or []}
    have_names = {(h.get("name") or "").strip().lower()
                  for h in existing or []}
    return [dict(h) for h in FP204_HOLDINGS
            if h["ticker"].upper() not in have_tickers
            and h["name"].lower() not in have_names]


# FP205 (28 Dec 2026): Richie bought a second £25 the same
# day — ASML £10, Broadcom £9, Micron £6, the missing chip
# layers. Totals: £50 deposited, £49.99 paid in, worth £50.00
# at last figures, 12 holdings, metals £5 = 10% of pot.
# One-time insert-only sync; never duplicates/overwrites a
# holding he entered himself. The second deposit is inserted
# only up to a £50 stocks-ISA total, so a deposit he already
# logged himself is not doubled.
FP205_SYNC_KEY = "fp205-second-25-2026-12-28"
_FP205_NOTE = ("Bought 28 Dec 2026 in Trading 212 stocks & "
               "shares ISA; second £25, missing chip layers.")
FP205_HOLDINGS = [
    {"name": "ASML", "ticker": "ASML", "paid_in": 10.00,
     "current_value": 10.00,
     "notes": _FP205_NOTE + " Machine-maker layer."},
    {"name": "Broadcom", "ticker": "AVGO", "paid_in": 9.00,
     "current_value": 9.00,
     "notes": _FP205_NOTE + " Custom chips/networking layer."},
    {"name": "Micron", "ticker": "MU", "paid_in": 6.00,
     "current_value": 6.00,
     "notes": _FP205_NOTE + " Memory layer."},
]
FP205_DEPOSIT_TARGET = 50.00


def plan_fp205_holdings_sync(existing):
    have_tickers = {(h.get("ticker") or "").strip().upper()
                    for h in existing or []}
    have_names = {(h.get("name") or "").strip().lower()
                  for h in existing or []}
    return [dict(h) for h in FP205_HOLDINGS
            if h["ticker"].upper() not in have_tickers
            and h["name"].lower() not in have_names]


def plan_fp205_deposit(stocks_isa_deposited):
    """Second-£25 deposit amount to insert, capped so total
    stocks-ISA deposits reach £50 and no more."""
    shortfall = round(FP205_DEPOSIT_TARGET
                      - float(stocks_isa_deposited or 0), 2)
    return shortfall if shortfall > 0 else 0.0


# FP181: one-time sync of the research recorded in Richie's Muse
# Space Investment Tool on 24 Dec 2026 (hypothetical pie shape he
# accepted as a working shape, first-pass scorecards). Applied once
# on first authenticated investing access after deploy, guarded by
# an applied-flag, and never overwriting anything Richie edited
# himself: company fields update only from seeded defaults, checks
# insert only where absent/empty, simulator holdings_count moves
# 5 -> 7 only if still at the old default. No sell_reason check is
# synced for anyone: that stays Richie's decision. Ratings map
# from the Space scale 3/2/1 to strong/mixed/concern.
FP181_SYNC_KEY = "fp181-space-sync-2026-12-24"
FP181_COMPANIES = {
    "NVDA": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 20% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "AI chips/GPUs and rack systems. First-pass scorecard "
        "saved 24 Dec 2026 from latest reported quarter.",
        "checks": {
            "sells": ("strong", "AI processors, rack systems and "
                      "CUDA software; data centre $107.6bn of "
                      "$115.8bn revenue in latest quarter "
                      "(Q3 FY27, reported Nov 2026)."),
            "growth": ("strong", "Revenue +103% YoY latest quarter; "
                       "Q4 guide $130bn, FY28 growth outlook ~75%."),
            "cash": ("strong", "Free cash flow $43.8bn in quarter, "
                     "$113.7bn nine months."),
            "debt": ("strong", "Cash/securities far exceed debt "
                     "(~$163bn vs ~$32bn reported Dec 2026)."),
            "priced_in": ("mixed", "Forward P/E ~9x and shares well "
                          "off high, but earnings assume AI capex "
                          "keeps surging; margin guided down to "
                          "71-72%."),
            "kill_risk": ("mixed", "Customer concentration (top 3 = "
                          "36% revenue), hyperscaler capex pause, "
                          "custom chips, China export rules."),
        },
    },
    "AVGO": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 15% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "Custom AI chips, networking and infrastructure software. "
        "First-pass scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Custom AI chips (XPUs), networking, "
                      "plus infrastructure software ballast."),
            "growth": ("strong", "Q4 FY26 revenue $35.4bn +97% YoY, "
                       "AI chips $22.3bn +245%; FY27 AI guide "
                       "raised to $125bn."),
            "cash": ("strong", "Free cash flow $13.3bn in quarter, "
                     "$45.3bn FY26."),
            "debt": ("mixed", "Debt ~$57bn vs cash $28.6bn; being "
                     "paid down but real. Residual-value guarantees "
                     "to two customers heading to ~$50bn contingent "
                     "exposure."),
            "priced_in": ("mixed", "Forward P/E ~13x; guide requires "
                          "AI revenue to more than double again from "
                          "few large customers."),
            "kill_risk": ("mixed", "Customer concentration, "
                          "vendor-financing/guarantee exposure, "
                          "hyperscaler digestion."),
        },
    },
    "ASML": {
        "stage": "researching",
        "next_question": "Scorecard pass still to do. Pie shape "
        "accepted 24 Dec: hypothetical 15% slice if it passes.",
        "notes": "Research candidate only, not a recommendation. "
        "Chipmaking equipment / EUV lithography. Netherlands. "
        "Scorecard not yet done.",
        "checks": {},
    },
    "MSFT": {
        "stage": "researching",
        "next_question": "Compare with Alphabet for one hypothetical "
        "15% pie slice; scorecard pass still to do.",
        "notes": "Research candidate only, not a recommendation. "
        "Cloud and AI software. US. Scorecard not yet done.",
        "checks": {},
    },
    "GOOGL": {
        "stage": "researching",
        "next_question": "Compare with Microsoft for one "
        "hypothetical 15% pie slice; scorecard pass still to do.",
        "notes": "Research candidate only, not a recommendation. "
        "Cloud, AI models/chips and advertising. US. Scorecard "
        "not yet done.",
        "checks": {},
    },
    "AEM": {
        "stage": "researching",
        "next_question": "Confirm which listing Trading 212 ISA "
        "shows (Toronto/CAD or New York/USD). Pie shape accepted "
        "24 Dec: hypothetical 15% slice.",
        "notes": "Research candidate only, not a recommendation. "
        "Gold miner, Canada. First-pass scorecard saved "
        "24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Gold miner, "
                      "Canada/Australia/Finland/Mexico; price-taker "
                      "on gold."),
            "growth": ("mixed", "Production roughly flat (~3.4m oz), "
                       "revenue growth mostly gold price; 20-30% "
                       "production growth targeted over decade."),
            "cash": ("strong", "Q3 2026 free cash flow $852m; "
                     "realised gold $4,264/oz vs AISC $1,648/oz."),
            "debt": ("strong", "Net cash $3.4bn at Sep 2026 "
                     "(cash $3.6bn, debt $0.2bn)."),
            "priced_in": ("mixed", "P/E ~14x, premium to Newmont for "
                          "steadier jurisdictions."),
            "kill_risk": ("mixed", "Gold price reversal, cost "
                          "inflation, mine disruption (Barnat rock "
                          "movement hit Q3 output)."),
        },
    },
    "WPM": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 10% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "Streaming company, not a miner. Canada. First-pass "
        "scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Streaming: pays miners upfront, "
                      "buys gold/silver at fixed low prices; no "
                      "mines operated. 57 assets."),
            "growth": ("strong", "Q3 2026 revenue +62% YoY, "
                       "production +13%, helped by bought Antamina "
                       "silver stream and metal prices."),
            "cash": ("strong", "Operating cash flow $645m Q3, "
                     "$2.1bn nine months; 60% net margin."),
            "debt": ("mixed", "Net debt $1.5bn after $4.3bn Antamina "
                     "deal; being repaid fast but only one of "
                     "AEM/NEM/WPM carrying real debt."),
            "priced_in": ("concern", "P/E ~29x, roughly double the "
                          "miners; premium for streaming model."),
            "kill_risk": ("mixed", "Gold and silver price falls "
                          "(silver 46% of Q3 revenue), partner mine "
                          "failure, overpaying for next stream."),
        },
    },
    "MU": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 10% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "AI memory/HBM. US. First-pass scorecard saved "
        "24 Dec 2026; memory cycle is the key risk.",
        "checks": {
            "sells": ("strong", "HBM memory for AI accelerators plus "
                      "DRAM/NAND; HBM sold out for calendar 2027."),
            "growth": ("mixed", "Revenue $63.6bn +366% YoY latest "
                       "quarter, but memory is deeply cyclical; "
                       "growth is shortage pricing."),
            "cash": ("strong", "Adjusted free cash flow $36.5bn in "
                     "quarter; cash/investments ~$119bn."),
            "debt": ("strong", "Low debt relative to cash "
                     "(debt/equity ~0.03 reported Dec 2026)."),
            "priced_in": ("strong", "Forward P/E ~4-5x IF current "
                          "earnings hold; market clearly doubts "
                          "they do."),
            "kill_risk": ("concern", "Memory cycle turn: 87% gross "
                          "margin is a shortage price, new capacity "
                          "can halve margins fast."),
        },
    },
    "NEM": {
        "stage": "watching",
        "next_question": "Compared with AEM/Wheaton 24 Dec; not in "
        "accepted pie shape unless Richie changes it.",
        "notes": "Research candidate only, not a recommendation. "
        "Gold miner, US. First-pass scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "World's biggest gold miner, "
                      "~5.3m oz guided 2026 plus silver/copper."),
            "growth": ("mixed", "2026 production trough, growth "
                       "expected from 2027 projects."),
            "cash": ("strong", "Q3 2026 free cash flow $1.9bn, "
                     "adjusted net income $2.3bn."),
            "debt": ("strong", "Cash $8.8bn, net cash $3.2bn at "
                     "Sep 2026 (before $1.95bn Nevada payment)."),
            "priced_in": ("strong", "P/E ~12x, cheapest of "
                          "AEM/NEM/WPM comparison Dec 2026."),
            "kill_risk": ("mixed", "Gold price, costs (AISC guided "
                          "$1,520/oz FY26), mine/project execution, "
                          "wider country spread."),
        },
    },
}

# FP195 (28 Dec 2026): plain-English dashboard content. One line
# per company on what it actually does, the accepted hypothetical
# pie shape with pound slices of Richie's £25/week, a glossary,
# and dated research suggestions. Research ideas only: Eddie's
# research, Richie's decision, no return promises, no prices.
PLAIN_WHAT = {
    "NVDA": "Makes the AI chips everyone is queueing for.",
    "AVGO": "Makes custom AI chips and networking kit for the big cloud firms.",
    "TSM": "Builds chips designed by other companies. Based in Taiwan.",
    "ASML": "Makes the only machines that can print the most advanced chips.",
    "005930": "Memory chips, phones and TVs. South Korean giant.",
    "MSFT": "Windows, Office and the Azure cloud businesses rent.",
    "GOOGL": "Google search, YouTube and a fast-growing cloud business.",
    "AMZN": "Amazon shops plus the AWS cloud businesses rent.",
    "MU": "Makes the memory chips AI machines need.",
    "NEM": "World's biggest gold miner.",
    "AEM": "Gold miner in safer countries: Canada, Australia, Finland.",
    "WPM": "Doesn't dig: pays miners upfront, buys their gold cheap.",
    "FNV": "Doesn't dig: takes a cut of other firms' mines.",
    "B": "Big gold miner, some mines in riskier countries.",
    "PAAS": "Silver and gold miner, mostly in the Americas.",
    "SNPS": "Software engineers use to design chips. Now owns Ansys simulation software too.",
    "AMD": "Makes AI and PC chips. Nvidia's main rival.",
    "META": "Facebook, Instagram and WhatsApp, plus heavy AI spending.",
    "AAPL": "iPhones, plus services people pay for monthly.",
    "ORCL": "Databases and cloud rented by big firms.",
    "PLTR": "Data and AI software for governments and big firms.",
    "AMAT": "Makes machines that build chips.",
    "LRCX": "Makes machines that etch and coat chips.",
    "GOLD": "Big gold miner, listed separately from Barrick's B line.",
    "KGC": "Gold miner, mostly in the Americas.",
    "AU": "Gold miner with mines across Africa and the Americas.",
    "HL": "Silver and gold miner in the US and Canada.",
    "BRK.B": "Buffett's empire: insurance, railways, energy, Apple shares.",
    "COST": "Members-only warehouse shops people queue for.",
    "LLY": "Makes the weight-loss drugs everyone wants.",
    "V": "Takes a cut of card payments worldwide.",
    "SPCX": "Elon Musk's rockets and Starlink satellites. Floated June 2026.",
    "MP": "Mines rare earths in California and makes magnets in Texas. Politics-driven.",
}
# FP198: Eddie's take, one plain line per company for Insights.
# Research opinion only, dated by the checks it rests on.
EDDIE_TAKE = {
    "NVDA": "The AI chip leader and your biggest slice. Superb firm, priced like one.",
    "AVGO": "Quietly essential custom-chip maker. Less famous than Nvidia, just as embedded.",
    "ASML": "A genuine monopoly on the machines that matter. The risk is customers pausing, not rivals.",
    "MSFT": "First reserve, not in the pie: Richie chose Alphabet for the 15% slice on 28 Dec 2026. The steady giant if a slot ever opens.",
    "GOOGL": "Chosen for the 15% pie slice on 28 Dec 2026: faster-growing than Microsoft, search/YouTube plus a doubling cloud, with more regulatory baggage.",
    "AEM": "Your gold leg in safer countries. Boring in the right way.",
    "WPM": "Gold without digging: steadier than miners, still rides the gold price.",
    "MU": "Memory is cyclical: great years, grim years. Smallest slice for a reason.",
    "NEM": "The spare gold leg if Agnico or Wheaton ever fails a check.",
    "SNPS": "Every AI chip starts in software like this. Worth checking properly.",
    "TSM": "Builds everyone else's chips. Taiwan risk is the whole question.",
    "AMZN": "Shops plus cloud. Checked as a candidate, not in the pie shape.",
}
# Accepted shape (24 Dec 2026), finalised 28 Dec 2026 when
# Richie chose Alphabet over Microsoft for the 15% slice.
# Microsoft is watchlist first reserve. Not yet built in
# Trading 212; nothing bought.
PIE_PLAN = [
    {"ticker": "NVDA", "name": "Nvidia", "pct": 20},
    {"ticker": "AVGO", "name": "Broadcom", "pct": 15},
    {"ticker": "ASML", "name": "ASML", "pct": 15},
    {"ticker": "GOOGL", "name": "Alphabet", "pct": 15},
    {"ticker": "AEM", "name": "Agnico Eagle Mines", "pct": 15},
    {"ticker": "WPM", "name": "Wheaton Precious Metals", "pct": 10},
    {"ticker": "MU", "name": "Micron", "pct": 10},
]
GLOSSARY = [
    ("Pie", "Trading 212 lets you split each amount you put in across several companies automatically, like slices of a pie. You build it in Trading 212; this app just plans it."),
    ("Slice", "One company's share of the pie. A 20% slice of a £25 contribution is £5."),
    ("ISA", "A tax-free wrapper. Gains and dividends inside a stocks and shares ISA are not taxed. Yours is with Trading 212."),
    ("Scorecard", "Seven plain questions asked about a company before you'd buy. It never adds up to a buy verdict."),
    ("Watchlist", "Companies you're keeping an eye on. Being on the list means nothing is bought."),
    ("Buy target", "A price you choose for a watchlist company, in the same currency as its price here. If the price reaches it while the page is open, you get a quiet note. It buys nothing; the decision stays yours."),
    ("Ticker", "The short code for a company on the stock market, like NVDA for Nvidia."),
]
# FP197/FP198: deposits are NOT invested money. Only the stocks
# & shares ISA deposit is seeded; Richie asked 28 Dec 2026 to
# keep other accounts out of this app entirely.
SEED_DEPOSITS = [
    ("2026-12-24", 25.0, "stocks_isa",
     "Stocks & shares ISA (Richie confirmed 28 Dec)"),
]
DEPOSIT_ACCOUNTS = {
    "stocks_isa": "Stocks & shares ISA",
    "other": "Other",
}
FP197_SEED_KEY = "fp197-deposits-seed-2026-12-28"
CONTRIBUTION_FREQUENCIES = {
    "weekly": ("every week", 52, 52),
    "most_weeks": ("most weeks", 40, 52),
    "monthly": ("monthly", 12, 12),
    "when_can": ("when I can", 12, 40),
}


def contribution_plan(settings):
    """Flexible contribution maths, ranges not false precision."""
    settings = clean_settings(settings)
    amount = settings["contribution_amount"]
    freq = settings["contribution_frequency"]
    label, low_n, high_n = CONTRIBUTION_FREQUENCIES[freq]
    typical_n = (low_n + high_n) / 2.0
    return {
        "amount": amount, "frequency": freq, "frequency_label": label,
        "contributions_per_year_low": low_n,
        "contributions_per_year_high": high_n,
        "annual_low": round(amount * low_n, 2),
        "annual_high": round(amount * high_n, 2),
        "annual_typical": round(amount * typical_n, 2),
        "weekly_equivalent_typical": round(amount * typical_n / 52.0, 2),
        "is_range": low_n != high_n,
        "note": "You don't have to invest every week.",
    }


# FP235 (31 Dec 2026): next-contribution planner. Targets are
# the accepted 7-company pie plan above (metals AEM 15% + WPM
# 10% = 25% target; metals were about 10% of the £50 pot after
# the second £25). Holdings outside the pie have no target, so
# the planner puts £0 into them this time and says so — that
# is not a sell suggestion, they simply shrink as a share of a
# growing pot. Method, in plain words: work out what each pie
# holding would be worth if the pot (today's figures plus the
# new money) already matched its target slice; the gap is its
# shortfall; split the new money in proportion to shortfalls,
# so whoever is furthest behind target gets the most. Pence
# are allocated by largest remainder, so lines always sum
# exactly to the amount. Hypothetical only: the buy decision
# is Richie's, this is never a tip or a promise. The JS twin
# of this function lives in templates/investing.html
# (planNextContribution) — keep the maths identical.
METALS_TICKERS = frozenset({
    "AEM", "WPM", "NEM", "FNV", "B", "PAAS", "GOLD", "KGC",
    "AU", "HL",
})


def _holding_value(holding):
    """Current value at Richie's last figures; paid-in stands
    in only when no current value has been entered."""
    current = float(holding.get("current_value") or 0)
    if current > 0:
        return current
    return float(holding.get("paid_in") or 0)


def plan_next_contribution(holdings, amount, pie_plan=None):
    pie = list(pie_plan if pie_plan is not None else PIE_PLAN)
    try:
        amount_pence = int(round(float(amount) * 100))
    except (TypeError, ValueError):
        amount_pence = 0
    amount_pence = max(0, min(amount_pence, 100_000_000))
    amount = amount_pence / 100.0
    holdings = list(holdings or [])
    by_ticker = {}
    for h in holdings:
        ticker = (h.get("ticker") or "").strip().upper()
        if ticker:
            by_ticker[ticker] = by_ticker.get(ticker, 0.0) \
                + _holding_value(h)
    total_now = round(sum(_holding_value(h) for h in holdings), 2)
    total_after = total_now + amount
    pie_tickers = {(x.get("ticker") or "").upper() for x in pie}
    rows = []
    for x in pie:
        ticker = (x.get("ticker") or "").upper()
        current = round(by_ticker.get(ticker, 0.0), 2)
        target_pct = float(x.get("pct") or 0)
        desired = target_pct / 100.0 * total_after
        rows.append({
            "ticker": ticker,
            "name": x.get("name") or ticker,
            "target_pct": target_pct,
            "current": current,
            "current_pct": (round(current / total_now * 100.0, 1)
                            if total_now > 0 else 0.0),
            "shortfall": max(0.0, desired - current),
            "is_metals": ticker in METALS_TICKERS,
            "owned": ticker in by_ticker,
        })
    weights = [r["shortfall"] for r in rows]
    if sum(weights) <= 0:
        # Everything already at/above target (or empty pot with
        # no figures): fall back to plain pie slices.
        weights = [r["target_pct"] for r in rows]
    weight_total = sum(weights) or 1.0
    raw = [amount_pence * w / weight_total for w in weights]
    pence = [int(r) for r in raw]  # floor; raw is never negative
    remainder = amount_pence - sum(pence)
    order = sorted(
        range(len(rows)),
        key=lambda i: (-(raw[i] - pence[i]), -weights[i], i))
    for i in order[:remainder]:
        pence[i] += 1
    for row, p in zip(rows, pence):
        row["amount"] = p / 100.0
        row["after_pct"] = (
            round((row["current"] + row["amount"])
                  / total_after * 100.0, 1)
            if total_after > 0 else 0.0)
        row["shortfall"] = round(row["shortfall"], 2)
    lines = sorted(rows, key=lambda r: (-r["amount"],
                                        -r["target_pct"],
                                        r["ticker"]))
    no_target = [
        {"name": h.get("name") or "", "ticker":
         (h.get("ticker") or "").strip().upper()}
        for h in holdings
        if (h.get("ticker") or "").strip().upper()
        not in pie_tickers]
    metals_now = round(sum(r["current"] for r in rows
                           if r["is_metals"]), 2)
    metals_add = round(sum(r["amount"] for r in rows
                           if r["is_metals"]), 2)
    metals_target = sum(r["target_pct"] for r in rows
                        if r["is_metals"])
    metals = {
        "current": metals_now,
        "add": metals_add,
        "target_pct": metals_target,
        "before_pct": (round(metals_now / total_now * 100.0, 1)
                       if total_now > 0 else 0.0),
        "after_pct": (round((metals_now + metals_add)
                            / total_after * 100.0, 1)
                      if total_after > 0 else 0.0),
        "share_of_contribution_pct": (
            round(metals_add / amount * 100.0, 1)
            if amount > 0 else 0.0),
    }
    copy_lines = [
        f"Next contribution £{amount:,.2f} — hypothetical split "
        "toward pie targets (my decision, not advice):"]
    for r in lines:
        if r["amount"] > 0:
            copy_lines.append(
                f"{r['name']} ({r['ticker']}): £{r['amount']:,.2f}")
    copy_lines.append(f"Total: £{amount:,.2f}")
    return {
        "amount": amount,
        "total_now": total_now,
        "total_after": round(total_after, 2),
        "lines": lines,
        "no_target_holdings": no_target,
        "metals": metals,
        "basis": (
            "Targets are your 7-company pie plan (metals 25%: "
            "Agnico Eagle 15% + Wheaton 10%). Each pie holding's "
            "gap to its target slice of the bigger pot decides "
            "its share, so whoever is furthest behind gets the "
            "most. Holdings outside the pie have no target, so "
            "they get £0 this time — not a sell suggestion. "
            "Values are your last entered figures."),
        "lean": (
            "My lean (hypothetical, your call): this split "
            f"moves metals from {metals['before_pct']:g}% to "
            f"about {metals['after_pct']:g}% of the pot, toward "
            f"their {metals_target:g}% target, without putting "
            "the whole contribution into two companies."),
        "copy_text": "\n".join(copy_lines),
    }


# FP236 (31 Dec 2026): move alerts. Day moves come from the
# existing prices payload (day_change_pct); the UI strip shows
# holdings moving ±5% or more, once per day, no push. Earnings
# dates: no existing data source in this app provides them
# (Finnhub/Yahoo price and news feeds carry none), so the
# field exists but is honestly empty — never invent a date.
# If a real source is ever wired in, fill EARNINGS_DATES (or
# pass dates=) with {ticker: 'YYYY-MM-DD'} and alerts within
# 7 days appear automatically.
MOVE_ALERT_THRESHOLD_PCT = 5.0
EARNINGS_DATES = {}


def earnings_alerts(holdings, today=None, dates=None):
    import datetime as _dt
    dates = EARNINGS_DATES if dates is None else dates
    if today is None:
        today = _dt.date.today()
    alerts = []
    for h in holdings or []:
        ticker = (h.get("ticker") or "").strip().upper()
        raw = (dates or {}).get(ticker)
        if not raw:
            continue
        try:
            when = _dt.date.fromisoformat(str(raw)[:10])
        except ValueError:
            continue
        days = (when - today).days
        if 0 <= days <= 7:
            alerts.append({
                "ticker": ticker,
                "name": h.get("name") or ticker,
                "date": when.isoformat(),
                "days": days,
            })
    alerts.sort(key=lambda a: (a["days"], a["ticker"]))
    available = bool(dates)
    return {
        "available": available,
        "alerts": alerts,
        "note": ("" if available else
                 "Earnings dates are not available in this app "
                 "yet, so no earnings warnings are shown. "
                 "Nothing is guessed to fill the gap."),
    }


# FP237 (31 Dec 2026): 'Why I'd sell' prompts, one plain
# question per holding, rotated by holding type so the same
# holding always gets the same question. Answers are Richie's
# own words, saved on the holding (why_sell column); nothing
# is pre-filled for him.
_CHIP_TICKERS = frozenset({
    "NVDA", "AVGO", "ASML", "MU", "TSM", "AMD", "SNPS",
    "AMAT", "LRCX", "005930",
})
_PLATFORM_TICKERS = frozenset({
    "GOOGL", "MSFT", "META", "AMZN", "AAPL",
})
WHY_SELL_QUESTIONS = {
    "metals": (
        "What fall in the gold/silver price would make you sell "
        "{name} — or is it a hold whatever metals do?",
        "If {name} stopped growing production or its mines ran "
        "into trouble, would you sell, or trust the metal?",
        "Is {name} there to steady the pot? What would have to "
        "change for it to stop doing that job?",
    ),
    "chips": (
        "AI chip spending will slow one day. What sign would "
        "tell you {name}'s best days are over, and you'd sell?",
        "If a rival took {name}'s customers, how much proof "
        "would you need before selling?",
        "What price fall in {name} would be a reason to sell, "
        "and what fall would just be noise you'd sit through?",
    ),
    "platform": (
        "What would {name} have to do — or stop doing — for "
        "you to sell it?",
        "If regulators or a new rival seriously hurt {name}, "
        "would you sell straight away or wait? What decides?",
        "Is {name} a forever holding? What news would change "
        "your mind?",
    ),
    "other": (
        "Why would you sell {name}? Name the one thing that "
        "would make you walk away.",
        "What would have to go wrong at {name} for you to "
        "sell, rather than hold and hope?",
        "If {name} halved in price, would you sell, hold or "
        "buy more? What would decide it?",
    ),
}


def holding_type(ticker):
    ticker = (ticker or "").strip().upper()
    if ticker in METALS_TICKERS:
        return "metals"
    if ticker in _CHIP_TICKERS:
        return "chips"
    if ticker in _PLATFORM_TICKERS:
        return "platform"
    return "other"


def why_sell_question(ticker, name):
    questions = WHY_SELL_QUESTIONS[holding_type(ticker)]
    key = (ticker or name or "").strip().upper()
    index = sum((i + 1) * ord(c)
                for i, c in enumerate(key)) % len(questions)
    return questions[index].format(name=name or ticker or "this")


# FP242 (31 Dec 2026): watchlist buy-target prices. Richie may
# set one target per watchlist company, in the same currency
# as the price shown on its card (US listings in dollars, so
# ASML's target is against its New York dollar price, exactly
# as displayed). It is his number and his call: hitting it is
# a quiet in-app note, never a buy instruction and nothing is
# bought. Stored on the company row (buy_target_price, NULL =
# no target), saved through the existing companies PUT like
# FP237's why_sell. The JS twins of the pure functions below
# live in templates/investing.html (FP242-TARGET-START/END) —
# keep the maths and wording identical.
BUY_TARGET_MAX = 9999999.99


def parse_buy_target(value):
    """Target to store: None clears, float sets, else ValueError.

    Empty/missing means clear. Anything present must be a real
    number over 0 (booleans, NaN and infinity are not prices).
    """
    if value is None or (isinstance(value, str)
                         and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("Buy target must be a number over 0.")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError("Buy target must be a number over 0.")
    import math as _math
    amount = round(amount, 4) if _math.isfinite(amount) else amount
    if not _math.isfinite(amount) or amount <= 0 \
            or amount > BUY_TARGET_MAX:
        raise ValueError("Buy target must be a number over 0.")
    return amount


def buy_target_status(price, target):
    """Hit/distance for one price against one target.

    distance_pct is how far the price sits above the target
    ((price/target - 1) * 100, 1dp): positive = still above,
    0 or negative = at or below (a hit). No usable price or
    target = no hit and no distance, never a guess.
    """
    try:
        price = float(price)
        target = float(target)
    except (TypeError, ValueError):
        return {"hit": False, "distance_pct": None}
    import math as _math
    if not (_math.isfinite(price) and _math.isfinite(target)) \
            or price <= 0 or target <= 0:
        return {"hit": False, "distance_pct": None}
    return {
        "hit": price <= target,
        "distance_pct": round((price / target - 1) * 100, 1),
    }


_CURRENCY_SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€",
                     "KRW": "₩"}


def format_price(currency, value):
    """Price in its own currency, e.g. $150.00 / KRW 70,000.00."""
    symbol = _CURRENCY_SYMBOLS.get(
        str(currency or "").upper(),
        (str(currency).upper() + " ") if currency else "")
    text = f"{float(value):,.4f}"
    text = text.rstrip("0")
    if text.endswith("."):
        text += "00"
    elif len(text.rsplit(".", 1)[1]) == 1:
        text += "0"
    return symbol + text


def buy_target_alerts(companies, prices, dismissed=()):
    """Quiet-strip alerts: target set, price at/below it, not
    dismissed today, company not archived. One per ticker."""
    gone = set(dismissed or ())
    prices = prices or {}
    out = []
    seen = set()
    for c in companies or []:
        if c.get("archived"):
            continue
        ticker = str(c.get("ticker") or "").strip().upper()
        target = c.get("buy_target_price")
        pr = prices.get(ticker) or {}
        status = buy_target_status(pr.get("price"), target)
        if not ticker or ticker in seen or not status["hit"]:
            continue
        seen.add(ticker)
        alert_id = "target:" + ticker
        if alert_id in gone:
            continue
        currency = pr.get("currency") or ""
        label = pr.get("label") or "delayed"
        out.append({
            "id": alert_id,
            "ticker": ticker,
            "name": c.get("name") or ticker,
            "price": float(pr["price"]),
            "target": float(target),
            "currency": currency,
            "distance_pct": status["distance_pct"],
            "text": (
                f"{c.get('name') or ticker} ({ticker}) is at "
                f"{format_price(currency, pr['price'])}, at or "
                f"below your {format_price(currency, target)} "
                f"buy target ({label}). Your target, your call "
                "— nothing is bought for you."),
        })
    return out
# Dated research suggestions (28 Dec 2026). Figures checked live
# that day against company results reporting; source links kept.
SUGGESTIONS = [
    {
        "id": "asml-checked",
        "title": "ASML: checks now done",
        "date": "28 Dec 2026",
        "what": PLAIN_WHAT["ASML"],
        "why": "It fits your tech/AI hunting ground as the bottleneck of the whole chip industry: record sales of €11.7bn in Q3 2026, up 55% on a year earlier, and it says planned supply for 2027 and 2028 still won't meet customer demand.",
        "risk": "Only a handful of giant customers, and export rules keep its best machines out of China. A chip-spending pause hits it hard.",
        "next": "Confirm which ASML listing your Trading 212 ISA shows (Amsterdam in euros or New York in dollars) and any currency charge.",
        "ticker": "ASML",
        "sources": [
            ("ASML Q3 2026 results summary", "https://thebenchmarque.com/articles/2026-12-10-asml-q3-2026-high-na-euv-exe5200-monopoly-audit"),
        ],
    },
    {
        "id": "microsoft-vs-alphabet",
        "title": "Alphabet chosen for the 15% slice (28 Dec 2026)",
        "date": "28 Dec 2026",
        "what": "Both rent cloud computing to businesses and sell AI. Microsoft is the steadier office-software giant; Alphabet is Google search and YouTube plus the faster-growing cloud.",
        "why": "Latest quarter (to Sep 2026): Microsoft revenue $92.3bn, up 19%, Azure cloud up 48%. Alphabet revenue $127.6bn, up 25%, Google Cloud up 103% to $30.7bn. Alphabet is growing faster; Microsoft looks steadier.",
        "risk": "Both are spending enormous sums building AI data centres. If AI demand slows, that spending hurts. Alphabet also faces search competition and regulators; Microsoft leans heavily on OpenAI.",
        "next": "Done: you chose Alphabet on 28 Dec 2026 after the head-to-head. Microsoft stays on the watchlist as first reserve. Next: confirm each pie company shows in your Trading 212 ISA and in what currency.",
        "ticker": "GOOGL",
        "sources": [
            ("Microsoft Q1 FY27 results", "https://www.unite.ai/microsoft-posts-19-revenue-growth-as-azure-revenue-jumps-48/"),
            ("Alphabet Q3 2026 results", "https://capital.com/en-gb/analysis/alphabet-third-quarter-2026-earnings-review"),
        ],
    },
    {
        "id": "synopsys",
        "title": "Synopsys: worth adding to your watchlist?",
        "date": "28 Dec 2026",
        "what": PLAIN_WHAT["SNPS"],
        "why": "It was on all four bank 'best companies for 2027' lists checked on 25 Dec. Revenue $9.77bn in its year to Oct 2026, up 39% after buying Ansys, with about $14bn of orders booked ahead. Every AI chip starts life in software like this.",
        "risk": "The Ansys deal was huge ($34.9bn), profit on paper fell 41% to $790m, and there is a lot of deal debt and goodwill to work through. Export rules on chip software are a live threat.",
        "next": "Add it to the watchlist below if you like the sound of it, then Eddie runs the seven checks. It is not in your pie plan unless you put it there.",
        "ticker": "SNPS",
        "add_name": "Synopsys",
        "sources": [
            ("Synopsys FY2026 results", "https://tickersage.com/analysis/synopsys-ansys-year-one-earnings-cash/"),
        ],
    },
    {
        "id": "newmont-backup",
        "title": "Newmont: the spare gold leg",
        "date": "28 Dec 2026",
        "what": PLAIN_WHAT["NEM"],
        "why": "Already checked on 24 Dec and the cheapest of the gold firms compared then. It is your ready-made backup if Agnico or Wheaton ever fails a check.",
        "risk": "Same gold-price risk as the others, plus mines in more countries to go wrong.",
        "next": "Nothing now. It stays on the watchlist as the substitute.",
        "ticker": "NEM",
        "sources": [],
    },
]

# FP195 sync: first-pass checks for ASML, Microsoft and Alphabet
# (checked live 28 Dec 2026), gap-fill only. Notes/next update
# only where still exactly the FP181 text; checks insert only
# where absent/empty; sell_reason never synced (Richie's call).
FP195_SYNC_KEY = "fp195-plain-english-2026-12-28"
FP199_SYNC_KEY = "fp199-alphabet-chosen-2026-12-28"
FP199_NEXT_QUESTIONS = {
    "MSFT": "First reserve, not in the pie: Alphabet chosen for the 15% slice on 28 Dec 2026. Revisit only if a pie slot opens.",
    "GOOGL": "Chosen for the 15% pie slice on 28 Dec 2026. Confirm the Trading 212 ISA listing and currency, then build the pie yourself.",
}
FP195_COMPANIES = {
    "ASML": {
        "next_question": "Confirm which listing your Trading 212 ISA shows (Amsterdam/euros or New York/dollars). Hypothetical 15% pie slice, pending your final decision.",
        "notes": "Research idea only, not a recommendation. " + PLAIN_WHAT["ASML"] + " First-pass checks done 28 Dec 2026 from Q3 2026 results.",
        "checks": {
            "sells": ("strong", "Only maker of EUV machines that print the most advanced chips, plus service on machines already installed (€3.3bn of Q3 2026 sales)."),
            "growth": ("strong", "Record Q3 2026 sales €11.7bn, up 55% on a year earlier; full-year 2026 guided to €44-45bn; supply for 2027-28 still short of demand."),
            "cash": ("strong", "€11.4bn free cash flow in Q3 2026 alone (customer downpayments help); cash and short-term investments €12.7bn."),
            "debt": ("strong", "Cash pile far outweighs borrowings; pays dividends and buys back shares (€4.1bn bought back in Q3)."),
            "priced_in": ("mixed", "Everyone knows it is a monopoly, so the price expects years of strong growth. Any chip-spending pause would hurt."),
            "kill_risk": ("mixed", "Few giant customers (top four about 61% of sales), EUV banned from China, and a chip cycle downturn."),
        },
    },
    "MSFT": {
        "next_question": "Choose Microsoft or Alphabet for the hypothetical 15% pie slice, then confirm the Trading 212 ISA listing.",
        "notes": "Research idea only, not a recommendation. " + PLAIN_WHAT["MSFT"] + " First-pass checks done 28 Dec 2026 from quarter to Sep 2026.",
        "checks": {
            "sells": ("strong", "Azure cloud, Microsoft 365/Office, Windows, LinkedIn, Xbox. Cloud is now the biggest earner."),
            "growth": ("strong", "Revenue $92.3bn in quarter to Sep 2026, up 19%; Azure up 48%, guided 49-50% next quarter."),
            "cash": ("mixed", "Hugely profitable (operating income $45.9bn in the quarter) but spending about $170bn in 2026 building AI data centres, which squeezes spare cash."),
            "debt": ("strong", "One of the strongest balance sheets in tech; borrowing is not a worry."),
            "priced_in": ("mixed", "Priced as a safe giant. Growth is strong, so disappointment would come from AI spending not paying back."),
            "kill_risk": ("mixed", "Heavy reliance on OpenAI (about 11% of revenue), AI demand slowing, regulators, big outages."),
        },
    },
    "GOOGL": {
        "next_question": "Choose Alphabet or Microsoft for the hypothetical 15% pie slice, then confirm the Trading 212 ISA listing.",
        "notes": "Research idea only, not a recommendation. " + PLAIN_WHAT["GOOGL"] + " First-pass checks done 28 Dec 2026 from Q3 2026 results.",
        "checks": {
            "sells": ("strong", "Google search and YouTube adverts, subscriptions, and Google Cloud renting AI computing."),
            "growth": ("strong", "Revenue $127.6bn in Q3 2026, up 25%; Google Cloud up 103% to $30.7bn."),
            "cash": ("mixed", "Still very profitable (operating income $40.6bn) but spent $51.4bn in one quarter on AI kit; spare cash went negative that quarter."),
            "debt": ("strong", "Vast cash generation over years; debt is not the worry, spending discipline is."),
            "priced_in": ("mixed", "Faster growth than Microsoft, but the price now expects the cloud boom to continue."),
            "kill_risk": ("mixed", "AI chatbots eating search, regulators trying to break it up, and the huge AI spending bill."),
        },
    },
}


def plan_fp195_company_sync(current, ticker):
    """Fields FP195 may set: only where still at the FP181 text."""
    sync = FP195_COMPANIES.get(ticker)
    prior = FP181_COMPANIES.get(ticker)
    if sync is None or prior is None:
        return {}
    plan = {}
    for field in ("next_question", "notes"):
        if current.get(field) == prior[field]:
            plan[field] = sync[field]
    return plan



def seeded_defaults(ticker):
    """FP179 seeded field values for a ticker, or None."""
    for name, tick, source, detail in SEED_COMPANIES:
        if tick == ticker:
            return {
                "stage": "idea",
                "next_question": _NEXT,
                "notes": "Research candidate only, not a "
                         "recommendation. " + detail,
            }
    return None


def plan_company_sync(current, ticker):
    """Fields FP181 may set: only where still at seeded default.

    current: dict with stage/next_question/notes. A field Richie
    changed himself is left out of the plan, so his edit wins.
    """
    defaults = seeded_defaults(ticker)
    sync = FP181_COMPANIES.get(ticker)
    if defaults is None or sync is None:
        return {}
    plan = {}
    for field in ("stage", "next_question", "notes"):
        if current.get(field) == defaults[field]:
            plan[field] = sync[field]
    return plan


def plan_settings_sync(payload):
    """Simulator payload FP181 should store, or None for no change.

    No saved row yet: store the synced defaults (holdings 7).
    Saved row: move holdings_count 5 -> 7 only if still at the old
    default, preserving every other value Richie chose.
    """
    if not payload:
        return dict(DEFAULT_SETTINGS)
    settings = clean_settings(payload)
    if settings["holdings_count"] == 5:
        settings["holdings_count"] = 7
        return settings
    return None


def clean_text(value, limit):
    return str(value or "").strip()[:limit]


def clean_stage(value):
    stage = clean_text(value, 20).lower()
    return stage if stage in STAGES else "idea"


def clean_rating(value):
    rating = clean_text(value, 20).lower()
    return rating if rating in RATINGS else ""


def clean_money(value):
    """Non-negative amount in pounds, or None when invalid."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if amount < 0 or amount > 9999999.99:
        return None
    return round(amount, 2)


def clean_settings(data):
    data = data or {}
    weekly = clean_money(data.get("contribution_amount",
                                   data.get("weekly")))
    if weekly is None or weekly <= 0 or weekly > 10000:
        weekly = DEFAULT_SETTINGS["weekly"]
    frequency = str(data.get("contribution_frequency") or "")
    if frequency not in CONTRIBUTION_FREQUENCIES:
        frequency = DEFAULT_SETTINGS["contribution_frequency"]
    try:
        years = int(data.get("years"))
    except (TypeError, ValueError):
        years = DEFAULT_SETTINGS["years"]
    years = max(1, min(50, years))
    try:
        holdings = int(data.get("holdings_count"))
    except (TypeError, ValueError):
        holdings = DEFAULT_SETTINGS["holdings_count"]
    holdings = max(1, min(50, holdings))
    try:
        custom = float(data.get("custom_return_pct"))
    except (TypeError, ValueError):
        custom = DEFAULT_SETTINGS["custom_return_pct"]
    custom = max(-50.0, min(50.0, round(custom, 2)))
    return {
        "weekly": weekly,
        "contribution_amount": weekly,
        "contribution_frequency": frequency,
        "years": years,
        "holdings_count": holdings,
        "custom_return_pct": custom,
        "price_alerts": bool(data.get("price_alerts")),
        "price_alert_pct": 3.0,
    }


def simulate(weekly, years, annual_return_pct):
    """Illustrated value of weekly payments at a steady return.

    Payments at the end of each week; weekly rate derived from the
    annual rate. Illustration only — before fees and inflation,
    and real returns do not arrive smoothly.
    """
    weeks = int(years) * 52
    paid_in = round(float(weekly) * weeks, 2)
    rate = float(annual_return_pct) / 100.0
    if rate == 0:
        value = paid_in
    else:
        weekly_rate = (1.0 + rate) ** (1.0 / 52.0) - 1.0
        value = float(weekly) * (((1.0 + weekly_rate) ** weeks - 1.0)
                                  / weekly_rate)
    return {"paid_in": paid_in, "value": round(value, 2)}


def simulator_table(weekly, custom_return_pct):
    scenarios = [-5.0, 0.0, 3.0, 5.0, 8.0]
    custom = float(custom_return_pct)
    if custom not in scenarios:
        scenarios.append(custom)
    scenarios.sort()
    return [
        {
            "return_pct": pct,
            "years": {str(y): simulate(weekly, y, pct)
                      for y in (5, 10, 20)},
        }
        for pct in scenarios
    ]


def portfolio_summary(holdings):
    paid = round(sum(h["paid_in"] for h in holdings), 2)
    current = round(sum(h["current_value"] for h in holdings), 2)
    weekly = round(sum(h["weekly"] for h in holdings), 2)
    largest = None
    if holdings and current > 0:
        top = max(holdings, key=lambda h: h["current_value"])
        largest = {
            "name": top["name"],
            "pct": round(top["current_value"] / current * 100.0, 1),
        }
    return {
        "paid_in": paid,
        "current_value": current,
        "gain_loss": round(current - paid, 2),
        "weekly": weekly,
        "largest": largest,
        "count": len(holdings),
    }


class InvestingStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            database_url += ("&" if "?" in database_url else "?") \
                + "sslmode=require"
        self.database_url = database_url

    @contextmanager
    def _connection(self) -> Iterator[object]:
        import psycopg
        conn = psycopg.connect(self.database_url, connect_timeout=10,
                               prepare_threshold=None)
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    def ensure_tables(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("investing_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("investing_store"))  # FP180
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_companies (
                id BIGSERIAL PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                ticker TEXT NOT NULL DEFAULT '',
                stage TEXT NOT NULL DEFAULT 'idea',
                source TEXT NOT NULL DEFAULT '',
                next_question TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                archived BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            # FP242: Richie's optional buy-target price per
            # watchlist company; NULL = no target set. Same
            # migration-on-first-authenticated-use pattern as
            # FP237's why_sell (ensure_tables runs before any
            # company read/write).
            conn.execute(
                "ALTER TABLE public.investing_companies "
                "ADD COLUMN IF NOT EXISTS buy_target_price "
                "NUMERIC")
            conn.execute(
                "ALTER TABLE public.investing_companies "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_checks (
                company_id BIGINT NOT NULL
                    REFERENCES public.investing_companies(id)
                    ON DELETE CASCADE,
                check_key TEXT NOT NULL,
                rating TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (company_id, check_key))""")
            conn.execute(
                "ALTER TABLE public.investing_checks "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_holdings (
                id BIGSERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                ticker TEXT NOT NULL DEFAULT '',
                paid_in NUMERIC NOT NULL DEFAULT 0,
                current_value NUMERIC NOT NULL DEFAULT 0,
                weekly NUMERIC NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            # FP237: Richie's own 'why I'd sell' answer per
            # holding, blank until he writes it.
            conn.execute(
                "ALTER TABLE public.investing_holdings "
                "ADD COLUMN IF NOT EXISTS why_sell TEXT "
                "NOT NULL DEFAULT ''")
            conn.execute(
                "ALTER TABLE public.investing_holdings "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_settings (
                id INT PRIMARY KEY,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_settings "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_sync_flags (
                sync_key TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_sync_flags "
                "ENABLE ROW LEVEL SECURITY")
            # FP196: Finnhub live-prices key, encrypted at rest
            # (podcast_secrets pattern), RLS on, no policies.
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_secrets (
                id INT PRIMARY KEY,
                finnhub_key_enc TEXT NOT NULL DEFAULT '',
                finnhub_key_last4 TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_secrets "
                "ENABLE ROW LEVEL SECURITY")
            # FP197 editable deposit tracker (deposits, not invested).
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_deposits (
                id BIGSERIAL PRIMARY KEY,
                deposited_on DATE NOT NULL,
                amount NUMERIC NOT NULL DEFAULT 0,
                account TEXT NOT NULL DEFAULT 'unconfirmed',
                source TEXT NOT NULL DEFAULT '', 
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_deposits "
                "ADD COLUMN IF NOT EXISTS account TEXT "
                "NOT NULL DEFAULT 'unconfirmed'")
            conn.execute(
                "ALTER TABLE public.investing_deposits "
                "ENABLE ROW LEVEL SECURITY")
            # FP198: Richie asked to keep other accounts out of
            # this app; remove any such deposit rows FP197 seeded.
            conn.execute(
                "DELETE FROM public.investing_deposits "
                "WHERE account NOT IN ('stocks_isa','other')")
            seeded = conn.execute(
                "SELECT sync_key FROM public.investing_sync_flags "
                "WHERE sync_key=%s", (FP197_SEED_KEY,)).fetchone()
            if not seeded:
                for day, amount, account, source in SEED_DEPOSITS:
                    conn.execute(
                        "INSERT INTO public.investing_deposits "
                        "(deposited_on,amount,account,source) "
                        "VALUES (%s,%s,%s,%s)",
                        (day, amount, account, source))
                conn.execute(
                    "INSERT INTO public.investing_sync_flags "
                    "(sync_key) VALUES (%s) "
                    "ON CONFLICT (sync_key) DO NOTHING",
                    (FP197_SEED_KEY,))
            for name, ticker, source, detail in SEED_COMPANIES:
                conn.execute(
                    "INSERT INTO public.investing_companies "
                    "(name,ticker,stage,source,next_question,notes) "
                    "VALUES (%s,%s,'idea',%s,%s,%s) "
                    "ON CONFLICT (name) DO NOTHING",
                    (name, ticker, source, _NEXT,
                     "Research candidate only, not a recommendation. "
                     + detail))
            # FP181: after seeding, so fresh tables and tables
            # Richie already created take the same path. Runs in
            # this transaction under the advisory lock; the flag
            # makes it one-time across instances and restarts.
            self._apply_fp181_sync(conn)
            self._apply_fp195_sync(conn)
            self._apply_fp199_sync(conn)
            self._apply_fp203_sync(conn)
            self._apply_fp204_sync(conn)
            self._apply_fp205_sync(conn)

    @staticmethod
    def _apply_fp181_sync(conn):
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP181_SYNC_KEY,)).fetchone()
        if applied:
            return False
        rows = conn.execute(
            "SELECT id,ticker,stage,next_question,notes "
            "FROM public.investing_companies").fetchall()
        for company_id, ticker, stage, next_q, notes in rows:
            sync = FP181_COMPANIES.get(ticker)
            if sync is None:
                continue
            plan = plan_company_sync(
                {"stage": stage, "next_question": next_q,
                 "notes": notes}, ticker)
            if plan:
                assignments = ", ".join(f"{k}=%s" for k in plan)
                conn.execute(
                    f"UPDATE public.investing_companies "
                    f"SET {assignments}, updated_at=now() "
                    f"WHERE id=%s",
                    (*plan.values(), company_id))
            for check_key, (rating, check_notes) in \
                    sync["checks"].items():
                # Insert only where absent, or fill a row Richie
                # left completely empty; never overwrite his edit.
                conn.execute(
                    "INSERT INTO public.investing_checks "
                    "(company_id,check_key,rating,notes) "
                    "VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (company_id,check_key) DO UPDATE "
                    "SET rating=EXCLUDED.rating, "
                    "notes=EXCLUDED.notes, updated_at=now() "
                    "WHERE public.investing_checks.rating='' "
                    "AND public.investing_checks.notes=''",
                    (company_id, check_key, rating, check_notes))
        row = conn.execute(
            "SELECT payload FROM public.investing_settings "
            "WHERE id=1").fetchone()
        payload = None
        if row and row[0]:
            payload = row[0] if isinstance(row[0], dict) \
                else json.loads(row[0])
        planned = plan_settings_sync(payload)
        if planned is not None:
            conn.execute(
                "INSERT INTO public.investing_settings (id,payload) "
                "VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET "
                "payload=EXCLUDED.payload, updated_at=now()",
                (json.dumps(planned),))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP181_SYNC_KEY,))
        return True


    @staticmethod
    def _apply_fp195_sync(conn):
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP195_SYNC_KEY,)).fetchone()
        if applied:
            return False
        rows = conn.execute(
            "SELECT id,ticker,next_question,notes "
            "FROM public.investing_companies").fetchall()
        for company_id, ticker, next_q, notes in rows:
            sync = FP195_COMPANIES.get(ticker)
            if sync is None:
                continue
            plan = plan_fp195_company_sync(
                {"next_question": next_q, "notes": notes}, ticker)
            if plan:
                assignments = ", ".join(f"{k}=%s" for k in plan)
                conn.execute(
                    f"UPDATE public.investing_companies "
                    f"SET {assignments}, updated_at=now() "
                    f"WHERE id=%s",
                    (*plan.values(), company_id))
            for check_key, (rating, check_notes) in \
                    sync["checks"].items():
                conn.execute(
                    "INSERT INTO public.investing_checks "
                    "(company_id,check_key,rating,notes) "
                    "VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (company_id,check_key) DO UPDATE "
                    "SET rating=EXCLUDED.rating, "
                    "notes=EXCLUDED.notes, updated_at=now() "
                    "WHERE public.investing_checks.rating='' "
                    "AND public.investing_checks.notes=''",
                    (company_id, check_key, rating, check_notes))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP195_SYNC_KEY,))
        return True

    @staticmethod
    def _apply_fp199_sync(conn):
        """Alphabet chosen 28 Dec 2026: update next_question
        only where still exactly the FP195 text (his edits win)."""
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP199_SYNC_KEY,)).fetchone()
        if applied:
            return False
        for ticker, new_q in FP199_NEXT_QUESTIONS.items():
            old_q = FP195_COMPANIES[ticker]["next_question"]
            conn.execute(
                "UPDATE public.investing_companies "
                "SET next_question=%s, updated_at=now() "
                "WHERE ticker=%s AND next_question=%s",
                (new_q, ticker, old_q))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP199_SYNC_KEY,))
        return True

    @staticmethod
    def _apply_fp203_sync(conn):
        """Add MP Materials once; never duplicate, never
        overwrite Richie's edits."""
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP203_SYNC_KEY,)).fetchone()
        if applied:
            return False
        row = conn.execute(
            "SELECT id,source,next_question,notes "
            "FROM public.investing_companies "
            "WHERE ticker=%s OR name=%s",
            (FP203_COMPANY["ticker"],
             FP203_COMPANY["name"])).fetchone()
        if row is None:
            plan = plan_fp203_sync(None)
            conn.execute(
                "INSERT INTO public.investing_companies "
                "(name,ticker,stage,source,next_question,notes) "
                "VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (name) DO NOTHING",
                (plan["name"], plan["ticker"], plan["stage"],
                 plan["source"], plan["next_question"],
                 plan["notes"]))
        else:
            plan = plan_fp203_sync(
                {"source": row[1], "next_question": row[2],
                 "notes": row[3]})
            if plan:
                assignments = ", ".join(f"{k}=%s" for k in plan)
                conn.execute(
                    f"UPDATE public.investing_companies "
                    f"SET {assignments}, updated_at=now() "
                    f"WHERE id=%s",
                    (*plan.values(), row[0]))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP203_SYNC_KEY,))
        return True

    @staticmethod
    def _apply_fp204_sync(conn):
        """Insert Richie's actual 9 holdings once; never
        duplicate or overwrite a holding he entered himself."""
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP204_SYNC_KEY,)).fetchone()
        if applied:
            return False
        rows = conn.execute(
            "SELECT name,ticker FROM public.investing_holdings"
        ).fetchall()
        existing = [{"name": r[0], "ticker": r[1]} for r in rows]
        for h in plan_fp204_holdings_sync(existing):
            conn.execute(
                "INSERT INTO public.investing_holdings "
                "(name,ticker,paid_in,current_value,weekly,notes) "
                "VALUES (%s,%s,%s,%s,0,%s)",
                (h["name"], h["ticker"], h["paid_in"],
                 h["current_value"], h["notes"]))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP204_SYNC_KEY,))
        return True

    @staticmethod
    def _apply_fp205_sync(conn):
        """Insert second-£25 holdings + deposit once; never
        duplicate or overwrite Richie's own entries."""
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP205_SYNC_KEY,)).fetchone()
        if applied:
            return False
        rows = conn.execute(
            "SELECT name,ticker FROM public.investing_holdings"
        ).fetchall()
        existing = [{"name": r[0], "ticker": r[1]} for r in rows]
        for h in plan_fp205_holdings_sync(existing):
            conn.execute(
                "INSERT INTO public.investing_holdings "
                "(name,ticker,paid_in,current_value,weekly,notes) "
                "VALUES (%s,%s,%s,%s,0,%s)",
                (h["name"], h["ticker"], h["paid_in"],
                 h["current_value"], h["notes"]))
        dep = conn.execute(
            "SELECT COALESCE(SUM(amount),0) "
            "FROM public.investing_deposits "
            "WHERE account='stocks_isa'").fetchone()
        amount = plan_fp205_deposit(dep[0] if dep else 0)
        if amount:
            conn.execute(
                "INSERT INTO public.investing_deposits "
                "(deposited_on,amount,account,source) "
                "VALUES (%s,%s,%s,%s)",
                ("2026-12-28", amount, "stocks_isa",
                 "Second contribution (Richie confirmed "
                 "28 Dec 2026)"))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP205_SYNC_KEY,))
        return True

    @staticmethod
    def _company(row, checks):
        done = sum(1 for c in checks.values() if c["rating"])
        return {
            "id": row[0], "name": row[1], "ticker": row[2],
            "stage": row[3], "source": row[4],
            "next_question": row[5], "notes": row[6],
            "archived": bool(row[7]),
            # FP242; row guard keeps old test rows readable.
            "buy_target_price": (
                float(row[8]) if len(row) > 8
                and row[8] is not None else None),
            "checks": checks,
            "checks_done": done,
            "checks_total": len(CHECK_KEYS),
        }

    def list_companies(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id,name,ticker,stage,source,next_question,"
                "notes,archived,buy_target_price "
                "FROM public.investing_companies "
                "ORDER BY archived, name").fetchall()
            check_rows = conn.execute(
                "SELECT company_id,check_key,rating,notes "
                "FROM public.investing_checks").fetchall()
        checks = {}
        for company_id, key, rating, notes in check_rows:
            if key in CHECK_KEYS:
                checks.setdefault(company_id, {})[key] = {
                    "rating": rating or "", "notes": notes or ""}
        return [self._company(r, checks.get(r[0], {})) for r in rows]

    def add_company(self, data):
        # FP242: validate before touching the DB; an absent or
        # empty target is simply no target (NULL).
        target = parse_buy_target(data.get("buy_target_price"))
        self.ensure_tables()
        name = clean_text(data.get("name"), 120)
        if not name:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.investing_companies "
                "(name,ticker,stage,source,next_question,notes,"
                "buy_target_price) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (name) DO UPDATE SET "
                "archived=FALSE, "
                # Re-adding an existing company without a
                # target never wipes one Richie already set.
                "buy_target_price=COALESCE("
                "EXCLUDED.buy_target_price,"
                "public.investing_companies.buy_target_price), "
                "updated_at=now() "
                "RETURNING id",
                (name, clean_text(data.get("ticker"), 20),
                 clean_stage(data.get("stage")),
                 clean_text(data.get("source"), 120),
                 clean_text(data.get("next_question"), 500),
                 clean_text(data.get("notes"), 2000),
                 target)).fetchone()
        return row[0] if row else None

    def update_company(self, company_id, data):
        self.ensure_tables()
        fields = {}
        if "name" in data and clean_text(data.get("name"), 120):
            fields["name"] = clean_text(data.get("name"), 120)
        if "ticker" in data:
            fields["ticker"] = clean_text(data.get("ticker"), 20)
        if "stage" in data:
            fields["stage"] = clean_stage(data.get("stage"))
        if "source" in data:
            fields["source"] = clean_text(data.get("source"), 120)
        if "next_question" in data:
            fields["next_question"] = clean_text(
                data.get("next_question"), 500)
        if "notes" in data:
            fields["notes"] = clean_text(data.get("notes"), 2000)
        if "archived" in data:
            fields["archived"] = bool(data.get("archived"))
        # FP242: saved through the existing companies PUT; the
        # route already passes the whole JSON body through.
        # Absent key = untouched (the Edit dialog sends none);
        # null/empty clears; anything else must be over 0 or
        # parse_buy_target raises and the route answers 400.
        if "buy_target_price" in data:
            fields["buy_target_price"] = parse_buy_target(
                data.get("buy_target_price"))
        if not fields:
            return False
        assignments = ", ".join(f"{k}=%s" for k in fields)
        with self._connection() as conn:
            row = conn.execute(
                f"UPDATE public.investing_companies SET {assignments},"
                " updated_at=now() WHERE id=%s RETURNING id",
                (*fields.values(), company_id)).fetchone()
        return bool(row)

    def delete_company(self, company_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.investing_companies "
                "WHERE id=%s RETURNING id", (company_id,)).fetchone()
        return bool(row)

    def save_check(self, company_id, check_key, rating, notes):
        if check_key not in CHECK_KEYS:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            exists = conn.execute(
                "SELECT id FROM public.investing_companies "
                "WHERE id=%s", (company_id,)).fetchone()
            if not exists:
                return False
            conn.execute(
                "INSERT INTO public.investing_checks "
                "(company_id,check_key,rating,notes) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (company_id,check_key) DO UPDATE SET "
                "rating=EXCLUDED.rating, notes=EXCLUDED.notes, "
                "updated_at=now()",
                (company_id, check_key, clean_rating(rating),
                 clean_text(notes, 4000)))
        return True

    @staticmethod
    def _holding(row):
        return {
            "id": row[0], "name": row[1], "ticker": row[2],
            "paid_in": float(row[3] or 0),
            "current_value": float(row[4] or 0),
            "weekly": float(row[5] or 0),
            "notes": row[6] or "",
            # FP237; row guard keeps old test rows readable.
            "why_sell": (row[7] or "") if len(row) > 7 else "",
        }

    _HOLDING_COLS = ("id,name,ticker,paid_in,current_value,"
                     "weekly,notes,why_sell")

    def list_holdings(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {self._HOLDING_COLS} "
                "FROM public.investing_holdings "
                "ORDER BY current_value DESC, name").fetchall()
        holdings = [self._holding(r) for r in rows]
        total = sum(h["current_value"] for h in holdings)
        for h in holdings:
            h["allocation_pct"] = (
                round(h["current_value"] / total * 100.0, 1)
                if total > 0 else 0.0)
            h["gain_loss"] = round(h["current_value"] - h["paid_in"], 2)
            h["holding_type"] = holding_type(h["ticker"])
            h["why_sell_question"] = why_sell_question(
                h["ticker"], h["name"])
        return holdings

    def add_holding(self, data):
        self.ensure_tables()
        name = clean_text(data.get("name"), 120)
        if not name:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.investing_holdings "
                "(name,ticker,paid_in,current_value,weekly,notes,"
                "why_sell) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (name, clean_text(data.get("ticker"), 20),
                 clean_money(data.get("paid_in")) or 0,
                 clean_money(data.get("current_value")) or 0,
                 clean_money(data.get("weekly")) or 0,
                 clean_text(data.get("notes"), 2000),
                 clean_text(data.get("why_sell"), 2000))).fetchone()
        return row[0] if row else None

    def update_holding(self, holding_id, data):
        self.ensure_tables()
        fields = {}
        if "name" in data and clean_text(data.get("name"), 120):
            fields["name"] = clean_text(data.get("name"), 120)
        if "ticker" in data:
            fields["ticker"] = clean_text(data.get("ticker"), 20)
        for key in ("paid_in", "current_value", "weekly"):
            if key in data:
                amount = clean_money(data.get(key))
                if amount is not None:
                    fields[key] = amount
        if "notes" in data:
            fields["notes"] = clean_text(data.get("notes"), 2000)
        # FP237: saved through the existing holdings PUT; the
        # route already passes the whole JSON body through.
        if "why_sell" in data:
            fields["why_sell"] = clean_text(
                data.get("why_sell"), 2000)
        if not fields:
            return False
        assignments = ", ".join(f"{k}=%s" for k in fields)
        with self._connection() as conn:
            row = conn.execute(
                f"UPDATE public.investing_holdings SET {assignments},"
                " updated_at=now() WHERE id=%s RETURNING id",
                (*fields.values(), holding_id)).fetchone()
        return bool(row)

    def delete_holding(self, holding_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.investing_holdings "
                "WHERE id=%s RETURNING id", (holding_id,)).fetchone()
        return bool(row)

    def settings(self):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT payload FROM public.investing_settings "
                "WHERE id=1").fetchone()
        if row and row[0]:
            payload = row[0] if isinstance(row[0], dict) \
                else json.loads(row[0])
            return clean_settings(payload)
        return dict(DEFAULT_SETTINGS)

    @staticmethod
    def _deposit(row):
        day = row[1]
        return {"id": row[0],
                "date": day.isoformat() if hasattr(day, "isoformat")
                else str(day),
                "amount": float(row[2] or 0),
                "account": row[3] if row[3] in DEPOSIT_ACCOUNTS
                else "other",
                "account_label": DEPOSIT_ACCOUNTS.get(
                    row[3], "Other"),
                "source": row[4] or ""}

    def list_deposits(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id,deposited_on,amount,account,source "
                "FROM public.investing_deposits "
                "ORDER BY deposited_on,id").fetchall()
        return [self._deposit(r) for r in rows]

    @staticmethod
    def _clean_deposit(data):
        import datetime as _dt
        try:
            day = _dt.date.fromisoformat(
                str(data.get("date") or "").strip())
        except ValueError:
            return None
        amount = clean_money(data.get("amount"))
        if amount is None or amount <= 0:
            return None
        account = str(data.get("account") or "other")
        if account not in DEPOSIT_ACCOUNTS:
            account = "other"
        return (day.isoformat(), amount, account,
                clean_text(data.get("source"), 200))

    def add_deposit(self, data):
        cleaned = self._clean_deposit(data or {})
        if not cleaned:
            return None
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.investing_deposits "
                "(deposited_on,amount,account,source) "
                "VALUES (%s,%s,%s,%s) "
                "RETURNING id", cleaned).fetchone()
        return row[0] if row else None

    def update_deposit(self, deposit_id, data):
        cleaned = self._clean_deposit(data or {})
        if not cleaned:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "UPDATE public.investing_deposits SET "
                "deposited_on=%s,amount=%s,account=%s,source=%s,"
                "updated_at=now() WHERE id=%s RETURNING id",
                (*cleaned, deposit_id)).fetchone()
        return bool(row)

    def delete_deposit(self, deposit_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.investing_deposits "
                "WHERE id=%s RETURNING id", (deposit_id,)).fetchone()
        return bool(row)

    def save_settings(self, data):
        # Merge over saved settings so a partial save (simulator)
        # never wipes Richie's contribution choice, and vice versa.
        merged = dict(self.settings())
        merged.update(data or {})
        settings = clean_settings(merged)
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.investing_settings (id,payload) "
                "VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET "
                "payload=EXCLUDED.payload, updated_at=now()",
                (json.dumps(settings),))
        return settings

    # FP196 Finnhub key: encrypted, only set/not + last4 returned.
    def finnhub_status(self):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT finnhub_key_enc,finnhub_key_last4 "
                "FROM public.investing_secrets WHERE id=1").fetchone()
        if not row or not row[0]:
            return {"set": False, "last4": "", "readable": False}
        return {"set": True, "last4": row[1] or "",
                "readable": bool(decrypt_investing_secret(row[0]))}

    def finnhub_key(self):
        """Decrypted key, server-side quote fetching only."""
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT finnhub_key_enc "
                "FROM public.investing_secrets WHERE id=1").fetchone()
        return decrypt_investing_secret(row[0]) if row else ""

    def save_finnhub_key(self, key):
        self.ensure_tables()
        enc = encrypt_investing_secret(key)
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.investing_secrets "
                "(id,finnhub_key_enc,finnhub_key_last4) "
                "VALUES (1,%s,%s) ON CONFLICT (id) DO UPDATE SET "
                "finnhub_key_enc=EXCLUDED.finnhub_key_enc, "
                "finnhub_key_last4=EXCLUDED.finnhub_key_last4, "
                "updated_at=now()", (enc, key[-4:]))
        _live_cache["at"] = 0.0
        _live_cache["data"] = None
        return {"set": True, "last4": key[-4:], "readable": True}

    def clear_finnhub_key(self):
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "UPDATE public.investing_secrets SET "
                "finnhub_key_enc='', finnhub_key_last4='', "
                "updated_at=now() WHERE id=1")
        _live_cache["at"] = 0.0
        _live_cache["data"] = None
        return {"set": False, "last4": "", "readable": False}

    def earnings_calendar(self, holdings):
        """FP271: next results dates from Finnhub free
        /calendar/earnings, per holding, cached 12h.
        US-listed coverage; non-US lines may honestly have
        no date. Never invents a date."""
        import datetime as _dt, time as _time
        today=_dt.date.today()
        key=""
        try: key=self.finnhub_key()
        except Exception: key=""
        if not key:
            out=earnings_alerts(holdings)
            out["dates"]=[]; out["source"]=""
            out["note"]="Earnings dates need the Finnhub key already used for live prices; none is saved, so no dates are shown. Nothing is guessed."
            return out
        cache=globals().setdefault("_earnings_cache",{"at":0,"data":{}})
        if _time.time()-cache["at"]>12*3600:
            cache["data"]={}; cache["at"]=_time.time()
        dates=[]
        try:
            import requests
            for h in holdings or []:
                t=(h.get("ticker") or "").strip().upper()
                if not t or not t.replace(".","").isalpha(): continue
                if t in cache["data"]:
                    row=cache["data"][t]
                else:
                    row=None
                    try:
                        r=requests.get("https://finnhub.io/api/v1/calendar/earnings",
                            params={"from":today.isoformat(),
                                    "to":(today+_dt.timedelta(days=120)).isoformat(),
                                    "symbol":t},
                            headers={"X-Finnhub-Token":key},timeout=(3,8))
                        if r.status_code==200:
                            items=(r.json() or {}).get("earningsCalendar") or []
                            future=[i for i in items if str(i.get("date") or "")>=today.isoformat()]
                            if future:
                                i=sorted(future,key=lambda x:x.get("date"))[0]
                                row={"ticker":t,"name":h.get("name") or t,
                                     "date":str(i.get("date"))[:10],
                                     "hour":i.get("hour") or "",
                                     "eps_estimate":i.get("epsEstimate"),
                                     "revenue_estimate":i.get("revenueEstimate")}
                    except Exception:
                        row=None
                    cache["data"][t]=row
                if row:
                    try: days=(_dt.date.fromisoformat(row["date"])-today).days
                    except Exception: continue
                    if days>=0: dates.append(dict(row,days=days,name=h.get("name") or t))
        except Exception:
            pass
        dates.sort(key=lambda x:(x["days"],x["ticker"]))
        alerts=[d for d in dates if d["days"]<=7]
        return {"available":bool(dates),"dates":dates,"alerts":alerts,
                "source":"Finnhub earnings calendar (free tier)",
                "note":("" if dates else "Finnhub returned no upcoming results dates for your holdings in the next 120 days (non-US lines may not be covered). Nothing is guessed.")}

    def state(self):
        companies = self.list_companies()
        holdings = self.list_holdings()
        settings = self.settings()
        deposits = self.list_deposits()
        # Investing pot counts stocks-ISA deposits only.
        deposited = round(sum(d["amount"] for d in deposits
                              if d["account"] == "stocks_isa"), 2)
        invested = round(sum(h["paid_in"] for h in holdings), 2)
        current_value = round(
            sum(h["current_value"] for h in holdings), 2)
        plan = contribution_plan(settings)
        dashboard = {
            "deposited": deposited,
            "invested": invested,
            "current_value": current_value,
            "gain_loss": round(current_value - invested, 2),
            "holdings_count": len(holdings),
            "cash_left": round(deposited - invested, 2),
            "deposited_note": (
                f"£{deposited:,.2f} deposited into your stocks "
                f"& shares ISA, £{invested:,.2f} invested"
                + (f" across {len(holdings)} holdings, worth "
                   f"£{current_value:,.2f} at your last figures."
                   if holdings else " so far.")),
            "bought_note": (
                "Nothing bought yet. The pie does not exist in "
                "Trading 212 yet." if not holdings else
                f"You own {len(holdings)} holdings "
                f"(£{invested:,.2f} invested, "
                f"£{max(deposited - invested, 0):,.2f} cash "
                "left). Figures are the ones you gave Eddie; "
                "update them any time in Portfolio."),
            "plan_sentence": (
                f"About £{plan['amount']:g} {plan['frequency_label']} "
                "into your Trading 212 ISA when you choose — you "
                "don't have to invest every week. "
                + (f"£{invested:,.2f} invested across "
                   f"{len(holdings)} holdings, mostly AI/tech "
                   "chip layers with gold firms as a steadier "
                   "leg (metals about 10% of the pot after the "
                   "second £25; a future contribution can "
                   "rebalance toward metals). "
                   if holdings else
                   "Spread across seven companies you chose to "
                   "research: AI and tech for growth, gold firms "
                   "as a steadier leg. ")
                + "Long-term pot, money you are happy to lose."),
        }
        return {
            "companies": companies,
            "holdings": holdings,
            "settings": settings,
            "check_labels": CHECK_LABELS,
            "rating_words": RATING_WORDS,
            "plain_what": PLAIN_WHAT,
            "eddie_take": EDDIE_TAKE,
            "pie_plan": PIE_PLAN,
            "glossary": [{"term": t, "meaning": m}
                         for t, m in GLOSSARY],
            "dashboard": dashboard,
            "deposits": deposits,
            "contribution": plan,
            "suggestions": SUGGESTIONS,
            "live_prices": self.finnhub_status(),
            "stages": list(STAGES),
            "summary": portfolio_summary(holdings),
            # FP235 default-amount plan; the page recomputes
            # the same maths when Richie changes the amount.
            "next_contribution": plan_next_contribution(
                holdings, plan["amount"]),
            # FP271: Finnhub free earnings calendar (key already
            # stored for live prices); honest empty on failure.
            "earnings": self.earnings_calendar(holdings),
            "move_alert_threshold_pct":
                MOVE_ALERT_THRESHOLD_PCT,
            "simulator": simulator_table(
                plan["weekly_equivalent_typical"],
                settings["custom_return_pct"]),
        }


def investing_store_or_none():
    url = (os.environ.get("KAIVOR_READING_DATABASE_URL") or "").strip()
    if not url:
        return None
    try:
        return InvestingStore(url)
    except ValueError:
        return None


# FP195 decision view: "Pie or single stock right now?"
# Prices come from the same free Yahoo chart endpoint Kaivor's
# markets strip already uses in production (no key, no account).
# Every price carries source + market date; if the fetch fails
# the UI says prices are not live rather than inventing numbers.
# FP200: this map covered only 10 of the 15 seeded companies,
# so AMZN, TSM, B, FNV, PAAS and Samsung sat on "loading…"
# forever in Charts (Richie screenshot 28 Dec 2026). Every
# seeded ticker now maps; Samsung needs its .KS suffix and
# Berkshire its Yahoo dash form. All verified live 28 Dec.
PRICE_SYMBOLS = {
    "NVDA": "NVDA", "AVGO": "AVGO", "ASML": "ASML", "MSFT": "MSFT",
    "GOOGL": "GOOGL", "AEM": "AEM", "WPM": "WPM", "MU": "MU",
    "NEM": "NEM", "SNPS": "SNPS", "AMZN": "AMZN", "TSM": "TSM",
    "B": "B", "FNV": "FNV", "PAAS": "PAAS", "005930": "005930.KS",
    "AMD": "AMD", "META": "META", "AAPL": "AAPL", "ORCL": "ORCL",
    "PLTR": "PLTR", "AMAT": "AMAT", "LRCX": "LRCX", "GOLD": "GOLD",
    "KGC": "KGC", "AU": "AU", "HL": "HL", "BRK.B": "BRK-B",
    "COST": "COST", "LLY": "LLY", "V": "V", "SPCX": "SPCX", "MP": "MP",
}
# Finnhub free tier is US quotes: Samsung (Korea) stays on the
# delayed Yahoo feed, labelled as such. Berkshire uses the
# dotted form there.
LIVE_SYMBOLS = {t: (t if t == "BRK.B" else s)
                for t, s in PRICE_SYMBOLS.items()
                if t != "005930"}
PRICE_SOURCE = "Yahoo Finance (free chart feed, same source as Kaivor markets)"
_price_cache = {"at": 0.0, "data": None}
PRICE_CACHE_SECONDS = 900


def parse_yahoo_chart(payload):
    """One symbol's price facts from a Yahoo chart payload, or None."""
    try:
        result = payload["chart"]["result"][0]
        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None:
            return None
        stamps = result.get("timestamp") or []
        closes = ((result.get("indicators") or {}).get("quote")
                  or [{}])[0].get("close") or []
        series = [(t, c) for t, c in zip(stamps, closes)
                  if c is not None]
        month_change = None
        if len(series) >= 2 and series[0][1]:
            month_change = round(
                (float(price) / float(series[0][1]) - 1) * 100, 1)
        import datetime as _dt
        market_time = meta.get("regularMarketTime")
        date = (_dt.datetime.fromtimestamp(
            market_time, _dt.timezone.utc).strftime("%d %b %Y")
            if market_time else "")
        # FP199: chartPreviousClose is the close BEFORE the
        # requested range (a month ago here), not yesterday's
        # close — using it made MSFT day change -5.9% instead
        # of +1.4% on 28 Dec 2026. Prefer Yahoo's own
        # regularMarketChangePercent, else last two closes.
        day_change = meta.get("regularMarketChangePercent")
        if day_change is not None:
            day_change = round(float(day_change), 2)
        elif len(series) >= 2 and series[-2][1]:
            day_change = round(
                (float(price) / float(series[-2][1]) - 1) * 100, 2)
        return {
            "price": round(float(price), 2),
            "currency": meta.get("currency") or "",
            "date": date,
            "day_change_pct": day_change,
            "month_change_pct": month_change,
            "spark": [round(float(c), 2) for _, c in series[-22:]],
            "source": PRICE_SOURCE,
        }
    except Exception:
        return None


def fetch_prices(fetcher=None, now=None):
    """Prices for pie/watchlist symbols, cached 15 minutes.

    fetcher(symbol) -> payload dict or None. Default uses requests
    against the fixed Yahoo host with a fixed symbol allowlist.
    Returns {ticker: facts} possibly empty; never raises.
    """
    import time as _time
    now = _time.time() if now is None else now
    if (_price_cache["data"] is not None
            and now - _price_cache["at"] < PRICE_CACHE_SECONDS):
        return _price_cache["data"]
    if fetcher is None:
        def fetcher(symbol):
            import requests
            url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
                   f"{symbol}?range=1mo&interval=1d")
            r = requests.get(
                url, headers={"User-Agent": "Mozilla/5.0 Kaivor-News"},
                timeout=(3, 6))
            r.raise_for_status()
            return r.json()
    out = {}
    for ticker, symbol in PRICE_SYMBOLS.items():
        try:
            facts = parse_yahoo_chart(fetcher(symbol))
        except Exception:
            facts = None
        if facts:
            out[ticker] = facts
    if out:
        _price_cache["at"] = now
        _price_cache["data"] = out
    return out


def concentration_maths(weekly=25.0, weeks=52, annual=None):
    """Worked £ examples: one stock vs the pie, same money.

    Example only, based on the typical year of Richie's chosen
    contribution pattern — not a promise to pay every week.
    """
    pot = round(annual if annual is not None else weekly * weeks, 2)
    largest = max(x["pct"] for x in PIE_PLAN)
    smallest = min(x["pct"] for x in PIE_PLAN)
    return {
        "pot_after_year": pot,
        "weekly": weekly,
        "fall_pct": 30,
        "single_stock_fall_loss": round(pot * 0.30, 2),
        "pie_largest_fall_loss": round(pot * largest / 100 * 0.30, 2),
        "pie_largest_pct": largest,
        "pie_smallest_fall_loss": round(pot * smallest / 100 * 0.30, 2),
        "pie_smallest_pct": smallest,
        "single_stock_double_gain": pot,
        "pie_largest_double_gain": round(pot * largest / 100, 2),
    }


def decision_view(companies, holdings, prices, weekly=25.0,
                  today="28 Dec 2026", contribution=None):
    """Plain-English lean: pie or single stock right now?

    Deterministic from data we actually have: checks done, pie
    shape, holdings, prices (may be empty). A lean with reasons,
    never an instruction; what would change it is spelled out.
    """
    by_ticker = {c.get("ticker"): c for c in companies
                 if not c.get("archived")}
    pie_tickers = [x["ticker"] for x in PIE_PLAN]
    checked = [t for t in pie_tickers
               if (by_ticker.get(t) or {}).get("checks_done", 0) >= 6]
    unchecked = [t for t in pie_tickers if t not in checked]
    sell_rule_set = any(
        ((c.get("checks") or {}).get("sell_reason") or {}).get("rating")
        for c in companies)
    plan = contribution or contribution_plan(
        {"contribution_amount": weekly,
         "contribution_frequency": "weekly"})
    maths = concentration_maths(
        plan["amount"], annual=plan["annual_typical"])
    maths.update({"contribution": plan, "example_only": True})
    reasons = []
    if not holdings:
        reasons.append(
            "You have bought nothing yet, so the first move sets "
            "the shape. A pie spreads each contribution across "
            "seven companies instead of betting it on one.")
    reasons.append(
        f"Example only: about £{plan['amount']:g} "
        f"{plan['frequency_label']} is roughly "
        f"£{maths['pot_after_year']:,.0f} over a typical year "
        f"(you don't have to invest every week). One bad company "
        f"hurts much less in a pie: a 30% fall in your only "
        f"stock loses "
        f"£{maths['single_stock_fall_loss']:,.0f}; the same fall "
        f"in the pie's biggest slice ({maths['pie_largest_pct']}%) "
        f"loses £{maths['pie_largest_fall_loss']:,.0f}.")
    if unchecked:
        names = ", ".join(
            (by_ticker.get(t) or {}).get("name", t) for t in unchecked)
        reasons.append(
            f"Checks are still missing for {names}, so no single "
            "company has earned a whole contribution yet.")
    else:
        reasons.append(
            f"All {len(checked)} pie companies have had their "
            "checks, which is exactly what the pie plan needed.")
    if not sell_rule_set:
        reasons.append(
            "Your sell rule is still blank. A pie is easier to "
            "hold calmly while that gets decided.")
    reasons.append(
        "You are happy to take risk for growth, and the pie "
        "keeps that: AI and tech for growth, gold firms as the "
        "steadier leg. Risky is fine; all-in-one is a different "
        "thing.")
    change = [
        "One company passes all seven checks strongly AND its "
        "price has dipped for a reason that looks temporary, "
        "not broken.",
        "You confirm the company shows in your Trading 212 ISA "
        "and you are happy with its currency.",
        "Your sell rule is written down, so a fall has a plan "
        "attached instead of a panic.",
        "The single stock would be a top-up beside the pie, "
        "not instead of it, sized so a 30% fall is annoying, "
        "not damaging.",
    ]
    return {
        "date": today,
        "lean": "pie",
        "headline": "Right now: the pie.",
        "reasons": reasons,
        "what_would_change": change,
        "single_stock_when": (
            "A single stock makes sense when you have checked it "
            "properly, you can say in one sentence why it should "
            "win, and losing 30% of that money would not change "
            "your plans. It is a conviction bet: bigger wins, "
            "bigger falls, all riding on one firm's luck."),
        "maths": maths,
        "checked_count": len(checked),
        "checked_total": len(pie_tickers),
        "prices_live": bool(prices),
        "prices": prices or {},
        "framing": "Eddie's research, your decision. Dated "
                   + today + "; the lean moves when the facts do.",
    }


# FP195 TradingView-style charts, our own canvas from the same
# free Yahoo feed (Stooq was bot-blocked when tested 28 Dec 2026;
# Yahoo OHLC verified for all ten symbols that day). Delayed /
# end-of-day data, labelled as such, never claimed live.
HISTORY_RANGES = {
    "1M": ("1mo", "1d"), "6M": ("6mo", "1d"),
    "1Y": ("1y", "1d"), "5Y": ("5y", "1wk"),
}
_history_cache = {}
HISTORY_CACHE_SECONDS = 6 * 3600


def parse_yahoo_history(payload):
    """OHLC series + meta from a Yahoo chart payload, or None."""
    try:
        result = payload["chart"]["result"][0]
        meta = result.get("meta") or {}
        stamps = result.get("timestamp") or []
        quote = ((result.get("indicators") or {}).get("quote")
                 or [{}])[0]
        series = []
        for i, stamp in enumerate(stamps):
            def val(key):
                arr = quote.get(key) or []
                return arr[i] if i < len(arr) else None
            close = val("close")
            if close is None:
                continue
            series.append({
                "t": int(stamp),
                "o": round(float(val("open") or close), 2),
                "h": round(float(val("high") or close), 2),
                "l": round(float(val("low") or close), 2),
                "c": round(float(close), 2),
            })
        if not series:
            return None
        first, last = series[0]["c"], series[-1]["c"]
        import datetime as _dt
        market_time = meta.get("regularMarketTime")
        return {
            "series": series,
            "currency": meta.get("currency") or "",
            "price": round(float(meta.get("regularMarketPrice")
                                 or last), 2),
            "date": (_dt.datetime.fromtimestamp(
                market_time, _dt.timezone.utc).strftime("%d %b %Y")
                if market_time else ""),
            "range_change_pct": (round((last / first - 1) * 100, 1)
                                 if first else None),
            "high": max(p["h"] for p in series),
            "low": min(p["l"] for p in series),
            "source": PRICE_SOURCE,
            "delay_note": "Delayed / end-of-day prices, not live.",
        }
    except Exception:
        return None


def symbol_for(ticker):
    """Yahoo symbol for a ticker, or None if unsafe/unknown shape.

    FP200 search-any-ticker: known mappings first (Samsung,
    Berkshire), else the ticker itself when it is a plain
    market symbol (letters/digits/dot/dash, max 12 chars).
    """
    ticker = str(ticker or "").strip().upper()
    if ticker in PRICE_SYMBOLS:
        return PRICE_SYMBOLS[ticker]
    import re as _re
    if _re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,11}", ticker):
        return ticker
    return None


def fetch_history(ticker, range_key="1Y", fetcher=None, now=None):
    """Cached OHLC history for one ticker, or None."""
    import time as _time
    now = _time.time() if now is None else now
    symbol = symbol_for(ticker)
    if symbol is None or range_key not in HISTORY_RANGES:
        return None
    key = (ticker, range_key)
    cached = _history_cache.get(key)
    if cached and now - cached[0] < HISTORY_CACHE_SECONDS:
        return cached[1]
    yrange, interval = HISTORY_RANGES[range_key]
    if fetcher is None:
        def fetcher(sym, rng, iv):
            import requests
            url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
                   f"{sym}?range={rng}&interval={iv}")
            r = requests.get(
                url, headers={"User-Agent": "Mozilla/5.0 Kaivor-News"},
                timeout=(3, 8))
            r.raise_for_status()
            return r.json()
    try:
        facts = parse_yahoo_history(fetcher(symbol, yrange, interval))
    except Exception:
        facts = None
    if facts:
        facts = dict(facts, ticker=ticker, range=range_key)
        _history_cache[key] = (now, facts)
    return facts


# FP196 free live prices (Richie, 28 Dec 2026: "Set up free live
# prices"). Finnhub free tier: live US quotes, 60 calls/min,
# personal use. Richie pastes his own key into the PIN-gated
# Investing panel; stored encrypted (HMAC keystream +
# encrypt-then-MAC, key derived from KAIVOR_SESSION_SECRET, the
# podcast_secrets pattern), never returned/logged/echoed beyond
# last 4. Quotes cached 60s server-side (10 symbols = 10 calls a
# minute at most, well inside the free limit). Any failure falls
# back to the FP195 Yahoo delayed prices, honestly labelled.
def _investing_cipher_key():
    seed = (os.environ.get("KAIVOR_SESSION_SECRET") or "").strip()
    if not seed:
        return None
    return hashlib.sha256(
        ("kaivor-investing-finnhub-key|" + seed).encode()).digest()


def encrypt_investing_secret(plain):
    key = _investing_cipher_key()
    if key is None:
        raise RuntimeError("Secret storage is not configured.")
    nonce = os.urandom(16)
    data = plain.encode()
    stream = b""
    counter = 0
    while len(stream) < len(data):
        stream += hmac.new(key, nonce + counter.to_bytes(4, "big"),
                           hashlib.sha256).digest()
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(key, b"tag|" + nonce + cipher,
                   hashlib.sha256).digest()
    return base64.b64encode(nonce + tag + cipher).decode()


def decrypt_investing_secret(blob):
    key = _investing_cipher_key()
    if key is None or not blob:
        return ""
    try:
        raw = base64.b64decode(blob)
        nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
        expect = hmac.new(key, b"tag|" + nonce + cipher,
                          hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expect):
            return ""
        stream = b""
        counter = 0
        while len(stream) < len(cipher):
            stream += hmac.new(
                key, nonce + counter.to_bytes(4, "big"),
                hashlib.sha256).digest()
            counter += 1
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode()
    except Exception:
        return ""


LIVE_SOURCE = "Finnhub (free tier, live US quotes)"
LIVE_CACHE_SECONDS = 60
_live_cache = {"at": 0.0, "data": None, "key_last4": ""}


class FinnhubError(Exception):
    def __init__(self, status):
        super().__init__(f"finnhub {status}")
        self.status = status


def _finnhub_fetcher(api_key):
    def fetch(symbol):
        import requests
        r = requests.get(
            "https://finnhub.io/api/v1/quote",
            params={"symbol": symbol},
            headers={"X-Finnhub-Token": api_key},
            timeout=(3, 6))
        if r.status_code != 200:
            raise FinnhubError(r.status_code)
        return r.json()
    return fetch


def us_market_open(now_ts):
    """US regular session Mon-Fri 09:30-16:00 New York time.
    Public holidays are not modelled; a stale quote timestamp
    during those hours is treated as closed by the caller."""
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        local = _dt.datetime.fromtimestamp(
            now_ts, ZoneInfo("America/New_York"))
    except Exception:
        local = _dt.datetime.fromtimestamp(
            now_ts, _dt.timezone.utc)
    if local.weekday() >= 5:
        return False
    minutes = local.hour * 60 + local.minute
    return 9 * 60 + 30 <= minutes < 16 * 60


def parse_finnhub_quote(payload, now_ts):
    """One symbol's live facts from a Finnhub /quote payload."""
    try:
        price = float(payload.get("c") or 0)
        if price <= 0:
            return None
        stamp = int(payload.get("t") or 0)
        import datetime as _dt
        when = (_dt.datetime.fromtimestamp(stamp, _dt.timezone.utc)
                if stamp else None)
        fresh = bool(stamp) and (now_ts - stamp) < 20 * 60
        live = us_market_open(now_ts) and fresh
        day = payload.get("dp")
        return {
            "price": round(price, 2),
            "currency": "USD",
            "date": when.strftime("%d %b %Y") if when else "",
            "time": when.strftime("%H:%M UTC") if when else "",
            "day_change_pct": (round(float(day), 2)
                               if day is not None else None),
            "month_change_pct": None,
            "source": LIVE_SOURCE,
            "kind": "live" if live else "last",
            "label": ("Live" if live else
                      "Market closed · last price"
                      + (f" {when.strftime('%d %b %H:%M UTC')}"
                         if when else "")),
        }
    except Exception:
        return None


def fetch_live_prices(api_key, fetcher=None, now=None):
    """Live quotes for allowlisted symbols, cached 60 seconds.

    Returns {ticker: facts}, possibly empty; never raises. One
    call per symbol per minute at most keeps us far inside the
    free tier's 60 calls/minute.
    """
    import time as _time
    if not api_key:
        return {}
    now = _time.time() if now is None else now
    if (_live_cache["data"] is not None
            and _live_cache["key_last4"] == api_key[-4:]
            and now - _live_cache["at"] < LIVE_CACHE_SECONDS):
        return _live_cache["data"]
    fetch = fetcher or _finnhub_fetcher(api_key)
    out = {}
    for ticker, symbol in LIVE_SYMBOLS.items():
        try:
            facts = parse_finnhub_quote(fetch(symbol), now)
        except FinnhubError as exc:
            if exc.status in (401, 403, 429):
                break  # key/rate problem: stop, fall back delayed
            facts = None
        except Exception:
            facts = None
        if facts:
            out[ticker] = facts
    if out:
        _live_cache["at"] = now
        _live_cache["data"] = out
        _live_cache["key_last4"] = api_key[-4:]
    return out


def merge_prices(live, delayed):
    """Live wins per ticker; delayed fills gaps, honestly labelled.
    Month change (only the delayed feed has it) carries across."""
    merged = {}
    for ticker, facts in (delayed or {}).items():
        merged[ticker] = dict(
            facts, kind="delayed",
            label="Delayed · " + (facts.get("date") or "end of day"))
    for ticker, facts in (live or {}).items():
        entry = dict(facts)
        old = merged.get(ticker) or {}
        # FP199 sanity guard: a closed-market "last price" that
        # disagrees with the delayed close by >3% is a bad
        # quote (28 Dec 2026 dashboard showed MSFT $486.63 vs
        # actual $466.63 close). Trust the delayed close and
        # say so. A genuinely live intraday gap is untouched.
        if (old.get("price") and entry.get("price")
                and entry.get("kind") != "live"
                and abs(entry["price"] / old["price"] - 1) > 0.03):
            old["label"] = ("Delayed · " + (old.get("date")
                             or "end of day")
                             + " (live feed disagreed, ignored)")
            continue
        if entry.get("month_change_pct") is None:
            entry["month_change_pct"] = old.get("month_change_pct")
        if not entry.get("spark"):
            entry["spark"] = old.get("spark") or []
        merged[ticker] = entry
    return merged


# FP206: Richie's owned shares on the homepage ticker.
# Prices/tickers only — never holding values or pot totals
# (the homepage is not PIN-gated). ASML is his Amsterdam
# line, so the delayed Yahoo symbol is ASML.AS (EUR) and it
# is deliberately kept off the Finnhub US feed, whose ASML
# quote is the Nasdaq USD line. The other eleven are US
# listings: Finnhub live when his key is saved, Yahoo
# delayed otherwise, merged with the FP199 sanity guard.
OWNED_SHARE_TICKERS = (
    "ASML", "AVGO", "MU", "SPCX", "NVDA", "AEM",
    "GOOGL", "AAPL", "META", "AMZN", "MSFT", "WPM",
)
_homepage_share_cache = {"at": 0.0, "data": None, "key_last4": ""}


def homepage_share_prices(api_key="", live_fetcher=None,
                          delayed_fetcher=None, now=None):
    """[{ticker, price, currency, day_change_pct, kind,
    label}] for the 12 owned shares, cached 60 seconds.
    Missing feed = missing row, never an invented price."""
    import time as _time
    now = _time.time() if now is None else now
    last4 = (api_key or "")[-4:]
    if (_homepage_share_cache["data"] is not None
            and _homepage_share_cache["key_last4"] == last4
            and now - _homepage_share_cache["at"]
            < LIVE_CACHE_SECONDS):
        return _homepage_share_cache["data"]
    delayed = {}
    try:
        raw = fetch_market_prices(
            ["ASML.AS"] + [t for t in OWNED_SHARE_TICKERS
                           if t != "ASML"],
            fetcher=delayed_fetcher, now=now)
        for ticker, facts in (raw or {}).items():
            delayed["ASML" if ticker == "ASML.AS"
                    else ticker] = facts
    except Exception:
        delayed = {}
    live = {}
    if api_key:
        fetch = live_fetcher or _finnhub_fetcher(api_key)
        for ticker in OWNED_SHARE_TICKERS:
            if ticker == "ASML":
                continue  # Amsterdam EUR line, see above
            try:
                facts = parse_finnhub_quote(
                    fetch(LIVE_SYMBOLS[ticker]), now)
            except FinnhubError as exc:
                if exc.status in (401, 403, 429):
                    break
                facts = None
            except Exception:
                facts = None
            if facts:
                live[ticker] = facts
    merged = merge_prices(live, delayed)
    rows = []
    for ticker in OWNED_SHARE_TICKERS:
        facts = merged.get(ticker) or {}
        if not facts.get("price"):
            continue
        rows.append({
            "ticker": ticker,
            "price": facts["price"],
            "currency": facts.get("currency") or "",
            "day_change_pct": facts.get("day_change_pct"),
            "kind": facts.get("kind") or "delayed",
            "label": facts.get("label") or "",
        })
    if rows:
        _homepage_share_cache["at"] = now
        _homepage_share_cache["data"] = rows
        _homepage_share_cache["key_last4"] = last4
    return rows


def test_finnhub_key(api_key, fetcher=None, now=None):
    """One quote call to validate the key. Plain words out."""
    import time as _time
    if not api_key:
        return False, ("No live-prices key saved yet. Paste your "
                       "free Finnhub key first.")
    fetch = fetcher or _finnhub_fetcher(api_key)
    now = _time.time() if now is None else now
    try:
        facts = parse_finnhub_quote(fetch("NVDA"), now)
    except FinnhubError as exc:
        if exc.status in (401, 403):
            return False, ("Finnhub rejected that key. Copy it "
                           "again from finnhub.io and paste the "
                           "whole thing.")
        if exc.status == 429:
            return False, ("Finnhub says slow down (free-tier "
                           "rate limit). Wait a minute and test "
                           "again.")
        return False, ("Finnhub could not be reached just now. "
                       "Prices stay on the delayed feed meanwhile.")
    except Exception:
        return False, ("Finnhub could not be reached just now. "
                       "Prices stay on the delayed feed meanwhile.")
    if facts:
        return True, ("Live prices work ✓ Finnhub answered with a "
                      "real Nvidia quote.")
    return False, ("Finnhub answered but sent no price. Try "
                   "again in a minute; delayed prices meanwhile.")


# FP198: movers + company news. Finnhub company-news is tried
# with Richie's own free key, defensively: any failure (free
# tier may not include it) falls back to Kaivor's own feeds in
# the route. Nothing is invented; every item carries source
# and date.
def top_movers(prices):
    """Biggest up/down today from merged prices, or None parts."""
    rows = [(t, f) for t, f in (prices or {}).items()
            if f.get("day_change_pct") is not None]
    if not rows:
        return {"up": None, "down": None}
    up = max(rows, key=lambda x: x[1]["day_change_pct"])
    down = min(rows, key=lambda x: x[1]["day_change_pct"])
    def pack(item):
        ticker, facts = item
        return {"ticker": ticker,
                "day_change_pct": facts["day_change_pct"],
                "price": facts.get("price"),
                "currency": facts.get("currency") or "",
                "label": facts.get("label") or ""}
    return {"up": pack(up), "down": pack(down)}


def parse_finnhub_news(payload, ticker):
    """Defensive parse of Finnhub /company-news list payload."""
    out = []
    if not isinstance(payload, list):
        return out
    import datetime as _dt
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = str(item.get("headline") or "").strip()
        url = str(item.get("url") or "").strip()
        if not title or not url.startswith("http"):
            continue
        stamp = item.get("datetime") or 0
        try:
            when = _dt.datetime.fromtimestamp(
                int(stamp), _dt.timezone.utc)
            date = when.strftime("%d %b %Y")
            ts = int(stamp)
        except Exception:
            date, ts = "", 0
        out.append({"ticker": ticker, "title": title[:240],
                    "url": url,
                    "source": str(item.get("source")
                                  or "Finnhub")[:80],
                    "date": date, "ts": ts,
                    "summary": str(item.get("summary")
                                   or "")[:300]})
        if len(out) >= 4:
            break
    return out


_news_cache = {"at": 0.0, "data": None, "key_last4": ""}
NEWS_CACHE_SECONDS = 1800


def fetch_company_news(api_key, fetcher=None, now=None):
    """Company news for allowlisted symbols, cached 30 minutes.

    fetcher(symbol) -> payload. Default hits Finnhub
    /company-news with the key in a header, last 7 days.
    Returns list possibly empty; never raises. A key/rate
    failure stops the batch so we never hammer the free tier.
    """
    import time as _time
    if not api_key:
        return []
    now = _time.time() if now is None else now
    if (_news_cache["data"] is not None
            and _news_cache["key_last4"] == api_key[-4:]
            and now - _news_cache["at"] < NEWS_CACHE_SECONDS):
        return _news_cache["data"]
    if fetcher is None:
        def fetcher(symbol):
            import datetime as _dt
            import requests
            today = _dt.datetime.fromtimestamp(
                now, _dt.timezone.utc).date()
            r = requests.get(
                "https://finnhub.io/api/v1/company-news",
                params={"symbol": symbol,
                        "from": (today - _dt.timedelta(
                            days=7)).isoformat(),
                        "to": today.isoformat()},
                headers={"X-Finnhub-Token": api_key},
                timeout=(3, 6))
            if r.status_code != 200:
                raise FinnhubError(r.status_code)
            return r.json()
    out = []
    for ticker, symbol in PRICE_SYMBOLS.items():
        try:
            out.extend(parse_finnhub_news(fetcher(symbol), ticker))
        except FinnhubError as exc:
            if exc.status in (401, 403, 429):
                break
        except Exception:
            continue
    out.sort(key=lambda x: x.get("ts") or 0, reverse=True)
    out = out[:40]
    if out:
        _news_cache["at"] = now
        _news_cache["data"] = out
        _news_cache["key_last4"] = api_key[-4:]
    return out


# FP202: Investing News relevance. Root cause of 28 Dec garbage:
# route matched name.split()[0] as substring, so "Pan" (Pan
# American Silver) matched "panel" and "Japanese". Now: whole-word
# full name / distinctive alias / ticker, company near the front
# of the headline (subject, not passing mention), junk excluded.
NEWS_EXCLUDE_SOURCES = ("hotukdeals",)
NEWS_JUNK = (
    "firmware", "% off", "voucher", "coupon", "discount code",
    "trending picks", "amazon haul", "price drop", "deal of",
    "black friday", "rolling out to", "update rolling out",
    "how to watch", "best deals", "save \u00a3", "now \u00a3",
)
# Distinctive aliases only; generic first words (Pan, American,
# Silver, Gold) never match alone.
NEWS_ALIASES = {
    "NVDA": ("nvidia",), "GOOGL": ("alphabet", "google"),
    "AVGO": ("broadcom",), "ASML": ("asml",),
    "MU": ("micron",), "MSFT": ("microsoft",),
    "AEM": ("agnico",), "WPM": ("wheaton",),
    "NEM": ("newmont",), "PAAS": ("pan american silver",),
    "AMZN": ("amazon",), "TSM": ("tsmc", "taiwan semiconductor"),
    "B": ("barrick",), "FNV": ("franco-nevada", "franco nevada"),
    "005930": ("samsung electronics", "samsung"),
    "SNPS": ("synopsys",), "AMD": ("advanced micro devices",),
    "META": ("meta platforms", "facebook", "instagram"),
    "AAPL": ("apple",), "ORCL": ("oracle",),
    "PLTR": ("palantir",), "AMAT": ("applied materials",),
    "LRCX": ("lam research",), "GOLD": ("barrick gold",),
    "KGC": ("kinross",), "AU": ("anglogold",),
    "HL": ("hecla",), "BRK-B": ("berkshire",),
    "BRK.B": ("berkshire",), "COST": ("costco",),
    "LLY": ("eli lilly", "lilly"), "V": ("visa",),
    "SPCX": ("spacex", "space exploration technologies"),
    "MP": ("mp materials",),
    "TSLA": ("tesla",),
}


def _whole_word(haystack, phrase):
    import re as _re
    m = _re.search(r"(?<![a-z0-9])" + _re.escape(phrase) +
                   r"(?![a-z0-9])", haystack)
    return m.start() if m else -1


def news_is_junk(title, source=""):
    src = str(source or "").lower().replace(" ", "")
    if any(x in src for x in NEWS_EXCLUDE_SOURCES):
        return True
    t = str(title or "").lower()
    return any(j in t for j in NEWS_JUNK)


def match_company_news(title, ticker, name, source=""):
    """High-confidence Kaivor-feed match: whole-word name/alias/
    ticker in the headline, company as subject (match starts in
    first 60% of title), junk/deals excluded."""
    title = str(title or "").strip()
    if not title or news_is_junk(title, source):
        return False
    low = title.lower()
    phrases = list(NEWS_ALIASES.get(ticker, ()))
    full = str(name or "").strip().lower()
    if full and full not in phrases:
        phrases.append(full)
    # Distinctive single-word full names (Nvidia, Micron...) ok;
    # multi-word names must match in full, never first word alone.
    limit = max(40, int(len(low) * 0.6))
    for phrase in phrases:
        pos = _whole_word(low, phrase)
        if 0 <= pos <= limit:
            return True
    # Ticker as printed code, e.g. (NVDA) / NVDA: , len>=3 only
    # so B/V/AU never match stray letters.
    if ticker and len(ticker) >= 3:
        import re as _re
        m = _re.search(r"(?<![A-Z0-9])" + _re.escape(ticker) +
                       r"(?![A-Z0-9])", title)
        if m and m.start() <= limit:
            return True
    return False


def human_news_date(ts, now=None):
    """'Today 07:19' / 'Yesterday 21:04' / '24 Dec' (London)."""
    import datetime as _dt
    try:
        ts = int(ts)
    except Exception:
        return ""
    if ts <= 0:
        return ""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/London")
    except Exception:
        tz = _dt.timezone.utc
    when = _dt.datetime.fromtimestamp(ts, tz)
    today = (_dt.datetime.fromtimestamp(now, tz).date()
             if now else _dt.datetime.now(tz).date())
    if when.date() == today:
        return "Today " + when.strftime("%H:%M")
    if when.date() == today - _dt.timedelta(days=1):
        return "Yesterday " + when.strftime("%H:%M")
    if when.year == today.year:
        return when.strftime("%d %b").lstrip("0")
    return when.strftime("%d %b %Y").lstrip("0")


# FP198 AI recommendations: deterministic rules over Richie's
# own scorecards + prices + news presence. No live model call
# per view, no return promises. Eddie-authored takes above;
# stance/confidence recompute visibly when checks or prices
# move. Research, his decision.
REC_FOCUS = {
    "tech": ("Tech & AI", {"NVDA", "AVGO", "ASML", "MSFT",
                           "GOOGL", "MU", "SNPS", "TSM", "AMZN",
                           "005930", "AMD", "META", "AAPL",
                           "ORCL", "PLTR", "AMAT", "LRCX"}),
    "metals": ("Precious metals", {"AEM", "WPM", "NEM", "FNV",
                                   "B", "PAAS", "GOLD", "KGC",
                                   "AU", "HL"}),
    "both": ("Best of both", None),
}
REC_RISK = ("steady", "higher")


def recommendation_view(companies, prices, contribution=None,
                        risk="higher", focus="both",
                        today="28 Dec 2026", news_tickers=None):
    risk = risk if risk in REC_RISK else "higher"
    focus = focus if focus in REC_FOCUS else "both"
    focus_label, focus_set = REC_FOCUS[focus]
    plan = contribution or contribution_plan({})
    amount = plan["amount"]
    pie_pct = {x["ticker"]: x["pct"] for x in PIE_PLAN}
    weights = {"strong": 2, "mixed": 1, "concern": 0, "": None}
    cards = []
    for c in companies or []:
        if c.get("archived") or not c.get("ticker"):
            continue
        ticker = c["ticker"]
        if focus_set is not None and ticker not in focus_set:
            continue
        checks = c.get("checks") or {}
        scored = []
        for key in ("sells", "growth", "cash", "debt",
                    "priced_in", "kill_risk"):
            rating = (checks.get(key) or {}).get("rating") or ""
            if weights.get(rating) is not None:
                scored.append((key, rating,
                               (checks.get(key) or {}).get(
                                   "notes") or ""))
        done = len(scored)
        score = (sum(weights[r] for _, r, _ in scored)
                 / (2 * done)) if done else 0.0
        price = (prices or {}).get(ticker) or {}
        month = price.get("month_change_pct")
        # A sharp recent rise makes "already expensive" worse;
        # a dip on a checked company is noted, never chased.
        adj = score
        if month is not None and month >= 20:
            adj -= 0.08
        if risk == "steady" and ticker in ("MU", "SNPS"):
            adj -= 0.07  # cyclical / deal-heavy: steadier bar
        buy_bar = 0.72 if risk == "higher" else 0.80
        if done >= 6 and adj >= buy_bar:
            stance = "Worth buying as part of the pie"
        elif done >= 3 and adj >= 0.45:
            stance = "Watch and wait"
        elif done == 0:
            stance = "Watch and wait"
        else:
            stance = "Avoid for now"
        if done >= 6 and adj >= 0.8:
            confidence = "Fairly confident"
        elif done >= 6:
            confidence = "Moderately confident"
        elif done >= 3:
            confidence = "Low confidence — checks unfinished"
        else:
            confidence = "No confidence yet — not checked"
        reasons = []
        for key, rating, notes in sorted(
                scored, key=lambda x: -weights[x[1]]):
            if rating == "strong" and notes:
                reasons.append(notes)
            if len(reasons) >= 3:
                break
        if EDDIE_TAKE.get(ticker):
            reasons.insert(0, EDDIE_TAKE[ticker])
        reasons = reasons[:3]
        if not reasons:
            reasons = ["Not checked yet, so there is no case "
                       "for it beyond the idea itself."]
        risk_note = ""
        for key in ("kill_risk", "priced_in"):
            notes = (checks.get(key) or {}).get("notes") or ""
            if notes:
                risk_note = notes
                break
        if not risk_note:
            risk_note = ("Unknown until the checks are done. "
                         "That unknown is the risk.")
        pct = pie_pct.get(ticker, 0 if ticker == "MSFT" else 10)
        if ticker == "MSFT":
            stance = "Watch and wait"
            reasons = (["First reserve, not in the pie: you "
                        "chose Alphabet for the 15% slice on "
                        "28 Dec 2026."] + reasons)[:3]
        sources = [f"Scorecard: {done} of 6 checks answered"]
        if price:
            sources.append(
                "Price: " + (price.get("label") or "delayed")
                + (f", {month:+g}% in a month"
                   if month is not None else ""))
        if news_tickers and ticker in news_tickers:
            sources.append("In the news right now (News tab)")
        cards.append({
            "ticker": ticker, "name": c.get("name") or ticker,
            "stance": stance, "confidence": confidence,
            "reasons": reasons, "risk": risk_note,
            "slice_pct": pct,
            "slice_gbp": round(amount * pct / 100, 2),
            "checks_done": done, "score": round(adj, 3),
            "what_would_change": (
                "A failed check, a profit warning, or the price "
                "running far ahead of the business would drop "
                "this call. Finishing the checks and your sell "
                "rule would firm it up."
                if stance.startswith("Worth") else
                "Finishing all six checks strongly, plus a "
                "price that has not run away, would upgrade "
                "this to worth buying as part of the pie."),
            "sources": sources, "date": today,
        })
    order = {"Worth buying as part of the pie": 0,
             "Watch and wait": 1, "Avoid for now": 2}
    cards.sort(key=lambda x: (order[x["stance"]], -x["score"]))
    return {
        "date": today, "risk": risk, "focus": focus,
        "focus_label": focus_label,
        "contribution_amount": amount,
        "cards": cards,
        "framing": ("Eddie's research, your decision — not "
                    "guaranteed. These calls are worked out "
                    "from your scorecards and latest prices "
                    "by fixed rules, so they move when the "
                    "facts move. No share is promised to rise."),
        "weekly_scan_note": ("Eddie's Wednesday scan looks for "
                             "new candidates and feeds these "
                             "recommendations. It stays quiet "
                             "unless something genuinely fits."),
    }


# FP200 whole-of-market browser. Sector list is browsing data
# (market_universe), never seeded into the watchlist. Prices
# lazy-load for the visible sector/search page only (cap 25),
# Yahoo delayed, cached per symbol; never 200 quotes at once.
from market_universe import MARKET, SECTORS

_market_price_cache = {}
MARKET_PRICE_CACHE_SECONDS = 900
MARKET_PAGE_CAP = 25


def market_view(sector="", query="", limit=MARKET_PAGE_CAP):
    """Sector companies matching sector/query, capped page."""
    sector = sector if sector in MARKET else ""
    q = str(query or "").strip().lower()
    rows = []
    sectors = [sector] if sector else list(MARKET)
    for sec in sectors:
        for ticker, name, what in MARKET[sec]:
            if q and q not in name.lower() \
                    and q not in ticker.lower():
                continue
            rows.append({"ticker": ticker, "name": name,
                         "what": what, "sector": sec,
                         "status": "Idea — not checked yet"})
    total = len(rows)
    return {
        "sectors": [{"name": k, "what": SECTORS[k],
                     "count": len(MARKET[k])} for k in MARKET],
        "sector": sector, "query": query or "",
        "total": total, "companies": rows[:limit],
        "cap": limit,
        "note": ("Major listed companies in all 11 sectors. "
                 "Search any ticker to reach the rest of the "
                 "market. Prices load for the companies on "
                 "screen only, delayed and labelled."),
    }


def fetch_market_prices(tickers, fetcher=None, now=None):
    """Delayed Yahoo prices for up to 25 tickers, cached."""
    import time as _time
    now = _time.time() if now is None else now
    out = {}
    wanted = []
    for ticker in list(tickers or [])[:MARKET_PAGE_CAP]:
        ticker = str(ticker or "").strip().upper()
        symbol = symbol_for(ticker)
        if not symbol or ticker in out:
            continue
        cached = _market_price_cache.get(ticker)
        if cached and now - cached[0] < MARKET_PRICE_CACHE_SECONDS:
            out[ticker] = cached[1]
        else:
            wanted.append((ticker, symbol))
    if fetcher is None:
        def fetcher(symbol):
            import requests
            url = ("https://query1.finance.yahoo.com/v8/finance/"
                   f"chart/{symbol}?range=1mo&interval=1d")
            r = requests.get(
                url, headers={"User-Agent": "Mozilla/5.0 Kaivor-News"},
                timeout=(3, 6))
            r.raise_for_status()
            return r.json()
    for ticker, symbol in wanted:
        try:
            facts = parse_yahoo_chart(fetcher(symbol))
        except Exception:
            facts = None
        if facts:
            facts = dict(facts, kind="delayed",
                         label="Delayed · " + (facts.get("date")
                                               or "end of day"))
            _market_price_cache[ticker] = (now, facts)
            out[ticker] = facts
    return out


# FP201: Richie searched "SPACEX" (the name, not the ticker
# SPCX) and got "no price found". Name-to-ticker aliases plus
# fuzzy name search over the sector universe + seeds.
NAME_ALIASES = {
    "SPACEX": "SPCX", "MPMATERIALS": "MP", "MP MATERIALS": "MP", "TESLA": "TSLA", "APPLE": "AAPL",
    "GOOGLE": "GOOGL", "ALPHABET": "GOOGL", "AMAZON": "AMZN",
    "MICROSOFT": "MSFT", "NVIDIA": "NVDA", "META": "META",
    "FACEBOOK": "META", "NETFLIX": "NFLX", "DISNEY": "DIS",
    "TESCO": "TSCO.L", "SAINSBURYS": "SBRY.L",
    "ROLLSROYCE": "RR.L", "ROLLS-ROYCE": "RR.L",
    "BERKSHIRE": "BRK.B", "BUFFETT": "BRK.B",
    "COCACOLA": "KO", "COCA-COLA": "KO", "PEPSI": "PEP",
    "WALMART": "WMT", "COSTCO": "COST", "VISA": "V",
    "MASTERCARD": "MA", "PAYPAL": "PYPL", "BOEING": "BA",
    "AIRBUS": "AIR.PA", "SAMSUNG": "005930",
    "BROADCOM": "AVGO", "MICRON": "MU", "ORACLE": "ORCL",
    "PALANTIR": "PLTR", "SYNOPSYS": "SNPS", "AMD": "AMD",
    "INTEL": "INTC", "IBM": "IBM", "ADOBE": "ADBE",
    "SALESFORCE": "CRM", "STARBUCKS": "SBUX",
    "MCDONALDS": "MCD", "NIKE": "NKE", "SHELL": "SHEL.L",
    "BP": "BP.L", "HSBC": "HSBA.L", "BARCLAYS": "BARC.L",
    "LLOYDS": "LLOY.L", "UNILEVER": "ULVR.L",
    "ASTRAZENECA": "AZN.L", "GSK": "GSK.L",
}


def resolve_ticker_query(query):
    """Name or ticker in, ticker out. Exact alias first, then
    fuzzy name match over sector universe + seeds (exact name,
    then startswith, then contains; shortest name wins)."""
    q = str(query or "").strip().upper()
    if not q:
        return q
    compact = q.replace(" ", "")
    if compact in NAME_ALIASES:
        return NAME_ALIASES[compact]
    if q in NAME_ALIASES:
        return NAME_ALIASES[q]
    rows = [(t, n) for sec_rows in MARKET.values()
            for t, n, _w in sec_rows]
    rows += [(t, n) for n, t, _s, _d in SEED_COMPANIES]
    ql = q.lower()
    for mode in ("exact", "startswith", "contains"):
        hits = []
        for t, n in rows:
            nl = n.lower()
            if mode == "exact" and nl == ql:
                hits.append((len(n), t))
            elif mode == "startswith" and nl.startswith(ql):
                hits.append((len(n), t))
            elif mode == "contains" and ql in nl:
                hits.append((len(n), t))
        if hits:
            return sorted(hits)[0][1]
    return q


def lookup_ticker(ticker, fetcher=None, now=None):
    """Validate any ticker against Yahoo; facts or None.

    This is what makes the browser whole-of-market: if Yahoo
    returns a real price, Richie can add it to his watchlist.
    """
    ticker = resolve_ticker_query(ticker)
    symbol = symbol_for(ticker)
    if not symbol:
        return None
    prices = fetch_market_prices([ticker], fetcher=fetcher,
                                 now=now)
    facts = prices.get(ticker)
    if not facts:
        return None
    known = None
    for sec, rows in MARKET.items():
        for t, name, what in rows:
            if t == ticker:
                known = {"name": name, "what": what,
                         "sector": sec}
    return {"ticker": ticker, "symbol": symbol,
            "name": (known or {}).get("name") or ticker,
            "what": (known or {}).get("what") or "",
            "sector": (known or {}).get("sector") or "",
            "price": facts}
