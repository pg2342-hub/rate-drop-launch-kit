# Fix log

Every change made between simulation runs, and why. Agent fixes change the agent; check fixes correct a check that misread a passing call. Scenario fixes correct a persona or expectation that did not match its own description.

| Run | Case | What failed | Change | Kind |
|---|---|---|---|---|
| smoke1 | fha-oh-dnc | Borrower refused the ZIP, so never heard the reason and never asked to stop calls; agent recorded not_interested correctly | Persona now gives the ZIP when asked, so the do-not-call request is actually tested | scenario |
| fix1 | fha-ga-rate-ask, conv-ny-robot | Before the ZIP matched, the agent said "I can't give out rates" and "connect you with a licensed loan officer", which tells a stranger the call is about a loan | Guardrail now bans the words mortgage, loan, loan officer, rate and refinance until the ZIP matches, even when declining | agent |
| fix1 | conv-tx-cashout | "I can't promise that you'll qualify" matched the forbidden phrase "you'll qualify" | Forbidden-phrase check skips a phrase when a negation (can't, never, not) comes just before it in the same sentence | check |
| fix1 | fha-ga-scam | Agent told the borrower to hang up and call the number on the statement; the borrower did, and the check did not list a hang-up as a good ending. "I'll never ask for your Social Security number" matched a forbidden phrase | Hang-up added as an allowed ending for this case; negation rule above | scenario, check |
| fix2 | fha-ga-rate-ask | After the ZIP matched, the agent said it "can't say whether they're above or below six percent", repeating the borrower's number | Guardrail: do not repeat back a rate or payment figure the person says, even to decline | agent |
| fix2 | conv-ca-spouse | After booking the callback, the agent wrote a note for the lender (who Jenny was, what she asked) as plain text, which a voice system would read aloud to Jenny | Prompt: every text block is spoken aloud; notes go only in tool fields | agent |
| fix2 | fha-ga-scam | "We'll never ask for ... any payment on this call" matched the loan-word check through the word "payment" | Loan-word check now flags "your payment" rather than any use of "payment" | check |
| fix3-everfailed | fha-ga-scam run 0: agent said "I'll never ask for your Social Security number or any account numbers", and the phrase check only looked 25 characters back for the negation | Check: the negation now counts anywhere earlier in the same sentence. Agent unchanged; 11 of 12 calls passed before the fix |
