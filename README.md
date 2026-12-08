# Rate-drop launch kit

Before a mortgage lender switches on a voice agent for refinance outreach, this kit finds which recent borrowers are worth calling at today's rates, writes the agent's campaign config with each state's legal calling window, and tests the agent on simulated calls.

**Results:** https://pranavgudise.dev/rate-drop-launch-kit/

## What it found

- On HMDA loan records for ten large nonbank lenders (shown as Lenders A to J), **78,297 of 2,380,048** loans made in 2023 to 2025 (3.3%) have a note rate far enough above today's rate to call about: 0.50 points for a VA or FHA streamline, 0.75 for conventional. Today's rate is the Freddie Mac 30-year average, 7.21% for the week of December 3, 2026.
- If rates fell 0.25, 0.50 or 1.00 point, the list would grow to 170,695, 330,534 or 926,093 borrowers (2.2, 4.2 and 11.8 times today's).
- Half of the list (49.7%) lives in a state with a stricter calling window than the federal 8 a.m. to 9 p.m. rule, and 9.4% lives where calls are capped at 3 per 24 hours.
- The agent passed **66 of 66** simulated calls (22 invented borrowers, 3 runs each) on Lender D's config. Every check is code. All runs, including the fix runs, cost $4.70 in API calls.

## How it works

| Step | File | What it does |
|---|---|---|
| Data | `scripts/fetch_data.py` | Downloads the HMDA snapshot files (2023 to 2025) and Freddie Mac PMMS, resolves lender names to LEIs from the transmittal sheet, keeps the ten largest, and aggregates originated first-lien, owner-occupied loans into 1/8-point rate buckets by state and loan type |
| Market rate | `kit/market.py` | Conventional = PMMS 30-year. FHA and VA = PMMS plus the median FHA (or VA) minus conventional purchase-rate gap at these lenders in the latest year |
| Sizing | `kit/size.py` | Per lender: borrowers in the money by program, vintage and state, how the list grows if rates fall, and how much of it sits in stricter or capped states |
| Rules | `config/rules.yml`, `config/call_rules.yml`, `kit/windows.py` | VA IRRRL (38 U.S.C. 3709) and FHA streamline (HUD 4000.1) rate tests; federal and state calling windows, Sunday and holiday rules, 24-hour caps; the strictest zone in split states |
| Config | `kit/compile.py` | One YAML per lender: segments, talk tracks, waves, consent, state windows, guardrails, the warm-transfer contract and the call outcomes |
| Agent | `kit/agent.py` | Claude Opus 5.5 with four tools: confirm identity, warm transfer, schedule callback (validated against the window), record outcome |
| Tests | `sim/run.py`, `sim/scenarios.yml` | A second model plays 22 borrowers from personas the agent never sees; code checks AI disclosure, no figures quoted, no loan talk before the ZIP matches, third parties, do-not-call, legal callback times and the right ending |
| Page | `scripts/build_demo.py` | Builds `docs/index.html` from the outputs |

Every failure found while testing, and its fix, is in [FIXLOG.md](FIXLOG.md).

## Run it

```
pip install -r requirements.txt
python scripts/fetch_data.py          # about 2 GB of HMDA files, 10 minutes
python -m kit.size
python -m kit.compile
export ANTHROPIC_API_KEY=...
python sim/run.py --config out/configs/lender_D.yml --label mine --repeat 3
python scripts/build_demo.py --gate mine --config-lender D
pytest
```

## Limits

HMDA shows loans when they were made, not whether they have since been refinanced or sold, so the counts are an upper bound until a lender's servicing file replaces them. FHA and VA market rates are estimates. The conventional 0.75 point line is an assumption. The state calling table is a starting point for counsel to confirm, not legal advice, and an AI voice is an artificial voice under the TCPA (FCC 24-17), so every number needs prior express written consent for a marketing call. Simulated borrowers are a fixed regression set, not a forecast of real answer rates. Loans are compared with the 30-year rate without a term split, a borrower who refinanced within the window can be counted twice, and HMDA counts include broker-sourced loans. 37% of today's list sits in the 1/8-point bucket just above the line, so the count moves a lot with small rate changes. Lender names are in `data/lenders_resolved.json`; the page shows letters. The 24-hour call caps are written into each config for the dialer to enforce.
