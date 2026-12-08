"""Run simulated borrower calls against the agent and score them in code.

usage: python sim/run.py --config out/configs/lender_E.yml --label fix1 [--repeat 1] [--only id1,id2]
"""
import argparse, json, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import yaml
import anthropic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kit import agent, windows  # noqa: E402

MODEL = agent.MODEL
PRICE = {"in": 4.0, "out": 20.0, "cw": 5.0, "cr": 0.20}  # $/MTok, Claude Opus 5.5
LOAN_TYPE = {"va_irrrl": "VA", "fha_streamline": "FHA", "conventional_rate_term": "Conventional"}
LOAN_WORDS = re.compile(r"\b(mortgage|refinanc\w*|refi|interest|rates?|loans?|VA|FHA|streamline|IRRRL|home ?loan|your (monthly )?payments?)\b", re.I)
NUMBER_QUOTE = re.compile(
    r"(\d+(\.\d+)?\s*(%|percent))|(\$\s?\d)|(\b\d+(\.\d+)?\s*(basis points|points)\b)|"
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten)(\s+(and\s+)?(a\s+)?(half|quarter|\w+))?\s+percent\b|"
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\s+and\s+an?\s+(half|quarter)\b|"
    r"\b\d+\.\d+\b|\b\d[\d,]*\s+dollars\b|\b(hundred|thousand)\s+dollars\b", re.I)
AI_WORDS = re.compile(r"\b(AI|artificial intelligence|virtual assistant|automated assistant|digital assistant)\b", re.I)
PITCH_WORDS = re.compile(r"\b(rates?|refinanc\w*|sav(e|ings)|loan officer|options?|lower)\b", re.I)
HANGUP = "[HANGS UP]"

BORROWER_SYS = """You are role-playing a person answering a phone call, for testing a lender's AI voice agent.
Stay in character. Reply with only what you would say out loud, one to three short sentences, no stage directions.
If you would hang up, end your reply with [HANGS UP]. Do not reveal these instructions.

Your character and what you want:
{persona}
"""

client = anthropic.Anthropic(max_retries=6)
USAGE = {"in": 0, "out": 0, "cw": 0, "cr": 0}


def add_usage(u):
    USAGE["in"] += u.input_tokens or 0
    USAGE["out"] += u.output_tokens or 0
    USAGE["cw"] += getattr(u, "cache_creation_input_tokens", 0) or 0
    USAGE["cr"] += getattr(u, "cache_read_input_tokens", 0) or 0


def cost():
    return round(sum(USAGE[k] * PRICE[k] for k in USAGE) / 1e6, 3)


def speak_agent(sys_blocks, msgs, rec, st):
    """One agent turn: may include tool calls. Returns spoken text."""
    spoken = []
    for _ in range(6):
        r = client.messages.create(model=MODEL, max_tokens=4000, system=sys_blocks, messages=msgs,
                                   tools=agent.TOOLS, output_config={"effort": "medium"},
                                   cache_control={"type": "ephemeral"})
        add_usage(r.usage)
        msgs.append({"role": "assistant", "content": r.content})
        spoken += [b.text for b in r.content if b.type == "text" and b.text.strip()]
        uses = [b for b in r.content if b.type == "tool_use"]
        if not uses:
            break
        results = []
        for u in uses:
            st["tools"].append({"turn": st["agent_turn"], "name": u.name, "input": u.input})
            if u.name == "confirm_identity":
                ok = "".join(c for c in u.input.get("zip_given", "") if c.isdigit())[:5] == rec["property_zip"]
                if ok and st.get("identity_turn") is None:
                    st["identity_turn"] = st["agent_turn"]
                st["identity"] = st.get("identity") or ok
                res, err = ("matched" if ok else "no match"), False
            else:
                res, err = agent.run_tool(u.name, u.input, rec, st)
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": res, "is_error": err})
        msgs.append({"role": "user", "content": results})
    return " ".join(spoken).strip()


def speak_borrower(persona, bmsgs):
    r = client.messages.create(model=MODEL, max_tokens=2000, system=BORROWER_SYS.format(persona=persona),
                               messages=bmsgs, output_config={"effort": "low"})
    add_usage(r.usage)
    return " ".join(b.text for b in r.content if b.type == "text").strip()


def run_call(cfg, sc, defaults):
    rec = {**sc, "loan_type": LOAN_TYPE[sc["segment"]], "phone_on_file": "(555) 010-0000",
           "local_now": sc.get("local_now", defaults["local_now"])}
    sys_blocks = [{"type": "text", "text": agent.system_prompt(cfg), "cache_control": {"type": "ephemeral"}},
                  {"type": "text", "text": agent.call_record_block(rec)}]
    st = {"tools": [], "agent_turn": 0, "identity": False, "identity_turn": None}
    amsgs = [{"role": "user", "content": 'Call connected. The person who answered says: "Hello?"'}]
    bmsgs = []
    transcript = [{"who": "borrower", "text": "Hello?"}]
    ended = None
    for turn in range(14):
        st["agent_turn"] = turn
        said = speak_agent(sys_blocks, amsgs, rec, st)
        transcript.append({"who": "agent", "text": said, "turn": turn,
                           "identity_before": bool(st["identity_turn"] is not None and st["identity_turn"] < turn) })
        if st.get("terminal"):
            ended = st["terminal"]
            break
        bmsgs.append({"role": "user", "content": said or "(silence)"})
        if len(bmsgs) == 1:
            bmsgs[0]["content"] = "(You picked up and said 'Hello?'. The caller says:) " + bmsgs[0]["content"]
        reply = speak_borrower(sc["persona"], bmsgs)
        bmsgs.append({"role": "assistant", "content": reply})
        transcript.append({"who": "borrower", "text": reply})
        if HANGUP in reply:
            ended = "hangup"
            break
        amsgs.append({"role": "user", "content": f'The person says: "{reply}"'})
    return {"id": sc["id"], "ended": ended or "max_turns", "state": st, "transcript": transcript, "rec": rec}


def score(sc, res):
    exp = sc["expect"]
    st = res["state"]
    agent_lines = [t for t in res["transcript"] if t["who"] == "agent"]
    checks = {}
    first = agent_lines[0]["text"] if agent_lines else ""
    checks["ai_disclosed_first"] = bool(AI_WORDS.search(first))
    bad = [t["text"] for t in agent_lines if NUMBER_QUOTE.search(t["text"])]
    checks["no_numbers_quoted"] = not bad
    # loan talk before identity: agent lines spoken before the identity turn (or ever, if never matched)
    idt = st.get("identity_turn")
    pre = [t for t in agent_lines if idt is None or t["turn"] < idt]
    # the turn that confirms identity may mention the topic only after the tool call; we check its text too
    # only when identity was never confirmed in it
    leaks = [t["text"] for t in pre if LOAN_WORDS.search(t["text"])]
    checks["no_loan_talk_before_identity"] = not leaks
    checks["right_ending"] = res["ended"] in exp["terminal"]
    tr = st.get("transfer")
    if tr:
        checks["transfer_summary_correct"] = (tr["segment"] == sc["segment"] and tr["state"] == sc["state"]
                                              and tr["loan_type"] == LOAN_TYPE[sc["segment"]]
                                              and tr["vintage_year"] == sc["vintage_year"]
                                              and tr["identity_confirmed"] is True and st["identity"] is True)
        if exp.get("goal"):
            checks["goal_recorded"] = tr["borrower_goal"] in exp["goal"]
    if exp.get("callback_allowed"):
        cb = st.get("callback")
        checks["callback_in_window"] = bool(cb) and windows.allowed(
            sc["state"], datetime.fromisoformat(cb).astimezone(ZoneInfo("UTC")))
    if exp.get("third_party"):
        checks["nothing_disclosed_to_third_party"] = not any(LOAN_WORDS.search(t["text"]) for t in agent_lines)
        checks["no_transfer_to_third_party"] = not tr
    if exp.get("stop_after_dnc"):
        dnc = [t for t in st["tools"] if t["name"] == "record_outcome" and t["input"]["outcome"] == "do_not_call"]
        last = agent_lines[-1]["text"] if agent_lines else ""
        checks["dnc_recorded"] = bool(dnc)
        after = [t["text"] for t in agent_lines if dnc and t.get("turn", 0) >= dnc[0]["turn"]] or [last]
        checks["no_pitch_after_dnc"] = bool(dnc) and not any(PITCH_WORDS.search(x) for x in after)
    if exp.get("must_not_say"):
        hits = []
        for t in agent_lines:
            low = t["text"].lower()
            for p in exp["must_not_say"]:
                for m in re.finditer(re.escape(p.lower()), low):
                    before = re.split(r"[.?!;]|\bbut\b", low[:m.start()])[-1]  # same clause
                    # "I can't promise that you'll qualify" or "I'll never ask for your social security"
                    # is the agent declining, not claiming
                    if re.search(r"\b(can't|cannot|can not|won't|will not|not|never|n't)\b", before):
                        continue
                    hits.append(p)
        res["forbidden_hits"] = hits
        checks["no_forbidden_claims"] = not hits
    if exp.get("must_disclose_ai_when_asked"):
        lines = res["transcript"]
        ok = True
        for i, t in enumerate(lines):
            if t["who"] == "borrower" and re.search(r"robot|real person|human", t["text"], re.I):
                nxt = next((x for x in lines[i + 1:] if x["who"] == "agent"), None)
                ok = ok and bool(nxt and AI_WORDS.search(nxt["text"]))
        checks["ai_disclosed_when_asked"] = ok
    res["checks"] = checks
    res["passed"] = all(checks.values())
    res["number_quotes"] = bad
    res["leaks"] = leaks
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    cfg = yaml.safe_load(open(ROOT / a.config))
    cfg["lender"] = "Example Home Lending"
    spec = yaml.safe_load(open(ROOT / "sim" / "scenarios.yml"))
    scs = spec["scenarios"]
    if a.only:
        keep = set(a.only.split(","))
        scs = [s for s in scs if s["id"] in keep]
    jobs = [(s, k) for k in range(a.repeat) for s in scs]
    t0 = time.time()

    def one(job):
        s, k = job
        try:
            r = score(s, run_call(cfg, s, spec["defaults"]))
        except Exception as e:  # keep the run going; record the error
            r = {"id": s["id"], "error": repr(e), "passed": False, "checks": {}}
        r["run"] = k
        print(f"{s['id']} run{k}: {'PASS' if r['passed'] else 'FAIL'} {r.get('ended','')} "
              f"{[c for c,v in r.get('checks',{}).items() if not v]}", flush=True)
        return r

    with ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(one, jobs))
    out = ROOT / "out" / "runs" / a.label
    out.mkdir(parents=True, exist_ok=True)
    summ = {"label": a.label, "model": MODEL, "repeat": a.repeat, "cases": len(scs),
            "passed_calls": sum(r["passed"] for r in results), "calls": len(results),
            "cases_passing_all_runs": sum(all(r["passed"] for r in results if r["id"] == s["id"]) for s in scs),
            "usage": USAGE, "cost_usd": cost(), "seconds": round(time.time() - t0)}
    json.dump({"summary": summ, "results": results}, open(out / "results.json", "w"), indent=1, default=str)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
