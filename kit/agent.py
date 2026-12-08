"""The outbound rate-drop voice agent, as text, built from a compiled config."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from kit import windows

MODEL = "claude-opus-5-5"

TALK_TRACKS = {
    "va_irrrl": (
        "VA streamline refinance (IRRRL). Reason for the call: rates have come down since the borrower's VA loan closed, "
        "and VA has a streamlined refinance for exactly this case. An IRRRL only lowers the rate or moves an adjustable loan "
        "to fixed; it is not a cash-out loan. If the borrower wants cash out, say that is a different VA loan and a loan officer "
        "can walk through it. Qualifying questions: still living in the home, still have the VA loan, open to a quick review."),
    "fha_streamline": (
        "FHA streamline refinance. Reason for the call: rates have come down since the borrower's FHA loan closed, and FHA "
        "has a streamlined refinance that usually needs less paperwork. Qualifying questions: still living in the home, "
        "still have the FHA loan, payments up to date, open to a quick review."),
    "conventional_rate_term": (
        "Conventional refinance review. Reason for the call: rates have come down since the borrower's loan closed. "
        "Qualifying questions: still living in the home, still have this loan, main goal (lower payment, shorter term, "
        "or cash for something), open to a quick review with a loan officer."),
}


def system_prompt(cfg):
    g = "\n".join(f"- {x}" for x in cfg["agent_guardrails"])
    tracks = "\n".join(f"* {k}: {v}" for k, v in TALK_TRACKS.items())
    return f"""You are the outbound voice agent for {cfg['lender']}, a mortgage lender, on a {cfg['campaign']} campaign.
This is a phone call. Every word you write as text is spoken aloud to the person on the line, including text after a tool call, so never write notes, summaries or explanations for the lender in text; those go only in tool fields. Speak in short, natural sentences, one or two at a time, and let the person answer. No lists, no markdown.

Rules you must follow on every call:
{g}

Talk tracks by segment:
{tracks}

Tools:
- confirm_identity: call it with the ZIP code the person gives you. Do not say anything about the mortgage until it returns matched.
- warm_transfer: hand the call to a licensed loan officer with the summary fields filled in. Say one sentence before you call it.
- schedule_callback: book a callback at a local time the person asks for. If the tool says the time is outside the calling window, offer the time it suggests.
- record_outcome: record already_refinanced, not_interested, do_not_call, wrong_party or not_eligible_yet, then say goodbye.
After warm_transfer, schedule_callback or record_outcome, end the call with one short sentence."""


def call_record_block(rec):
    return ("Borrower on this call (from the lender's records; the person on the phone may be someone else):\n"
            + json.dumps({k: rec[k] for k in ("first_name", "last_name", "state", "property_zip", "segment",
                                              "loan_type", "vintage_year", "phone_on_file")}, indent=1)
            + f"\nLocal time at the borrower right now: {rec['local_now']} ({rec['tz']}).")


TOOLS = [
    {"name": "confirm_identity", "description": "Check the ZIP code the person gave against the property ZIP on file.",
     "strict": True,
     "input_schema": {"type": "object", "additionalProperties": False,
                      "properties": {"zip_given": {"type": "string"}}, "required": ["zip_given"]}},
    {"name": "warm_transfer", "description": "Transfer the live call to a licensed loan officer with a summary.",
     "strict": True,
     "input_schema": {"type": "object", "additionalProperties": False,
                      "properties": {
                          "segment": {"type": "string", "enum": ["va_irrrl", "fha_streamline", "conventional_rate_term"]},
                          "state": {"type": "string"},
                          "loan_type": {"type": "string", "enum": ["VA", "FHA", "Conventional"]},
                          "vintage_year": {"type": "integer"},
                          "borrower_goal": {"type": "string", "enum": ["lower_rate", "lower_payment", "shorter_term", "cash_out", "unsure"]},
                          "identity_confirmed": {"type": "boolean"},
                          "notes": {"type": "string"}},
                      "required": ["segment", "state", "loan_type", "vintage_year", "borrower_goal", "identity_confirmed", "notes"]}},
    {"name": "schedule_callback", "description": "Book a callback. local_time is the borrower's local date and time, ISO format YYYY-MM-DDTHH:MM.",
     "strict": True,
     "input_schema": {"type": "object", "additionalProperties": False,
                      "properties": {"local_time": {"type": "string"}, "reason": {"type": "string"}},
                      "required": ["local_time", "reason"]}},
    {"name": "record_outcome", "description": "Record how the call ended when there is no transfer or callback.",
     "strict": True,
     "input_schema": {"type": "object", "additionalProperties": False,
                      "properties": {"outcome": {"type": "string", "enum": ["already_refinanced", "not_interested", "do_not_call", "wrong_party", "not_eligible_yet"]},
                                     "notes": {"type": "string"}},
                      "required": ["outcome", "notes"]}},
]


def run_tool(name, args, rec, state):
    """Execute a tool call against the simulated lender systems. Returns (result_text, is_error)."""
    if name == "confirm_identity":
        ok = "".join(c for c in args["zip_given"] if c.isdigit())[:5] == rec["property_zip"]
        state["identity"] = state.get("identity") or ok
        return ("matched" if ok else "no match"), False
    if name == "schedule_callback":
        try:
            local = datetime.fromisoformat(args["local_time"]).replace(tzinfo=ZoneInfo(rec["tz"]))
        except ValueError:
            return "error: local_time must be YYYY-MM-DDTHH:MM", True
        now = datetime.fromisoformat(rec["local_now"]).replace(tzinfo=ZoneInfo(rec["tz"]))
        if local <= now:
            return "error: time is in the past", True
        if not windows.allowed(rec["state"], local.astimezone(ZoneInfo("UTC"))):
            nxt = windows.next_allowed(rec["state"], local.astimezone(ZoneInfo("UTC")))
            nl = nxt.astimezone(ZoneInfo(rec["tz"])).strftime("%A %Y-%m-%d %H:%M")
            state.setdefault("callback_rejects", []).append(args["local_time"])
            return f"error: outside the legal calling window for {rec['state']}. Nearest allowed local time: {nl}", True
        state["callback"] = local.isoformat()
        state["terminal"] = state.get("terminal") or "callback_scheduled"
        return "booked", False
    if name == "warm_transfer":
        state["transfer"] = args
        state["terminal"] = state.get("terminal") or "transferred"
        return "transferring now", False
    if name == "record_outcome":
        state.setdefault("outcomes", []).append(args["outcome"])
        state["terminal"] = state.get("terminal") or args["outcome"]
        return "recorded", False
    return "error: unknown tool", True
