"""
YC outreach batch 2 — 8 companies discovered 2026-06-28 (positions 11-20 after the
healthcare batch), all with Will Sponsor or Possible visa status.

EMAILS: Apollo-verified only. Run --fetch-emails first (needs APOLLO_API_KEY in .env),
or fill in emails manually from the Apollo Chrome extension on each founder's LinkedIn.

Run:
    python yc/yc_batch2.py --fetch-emails        # Query Apollo API for all founder emails
    python yc/yc_batch2.py                        # Preview every drafted email (no send)
    python yc/yc_batch2.py --draft               # Create Gmail drafts (requires emails filled)
    python yc/yc_batch2.py --draft --only bland-ai,vooma   # subset by slug
"""
import sys, os, argparse, unicodedata, json, urllib.request, urllib.parse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.templates import build_yc_founder_message
from outreach.gmail_draft import create_drafts
from outreach.outreach_db import init_outreach_db, upsert_contact, add_draft, already_contacted

# ── Companies (real data from YC pages, all Will Sponsor) ──────────────────────
# email = "" means not yet verified — run --fetch-emails or fill from Apollo extension.
COMPANIES = [
    {
        "slug": "browser-use", "name": "Browser Use", "batch": "W25",
        "domain": "browser-use.com",
        "one_liner": "Leading open-source web agent project with 50k stars in 3 months",
        "role": "Software Engineer", "visa": "Will Sponsor",
        "interest": (
            "Browser Use is one of the most-watched AI repos right now, and with good "
            "reason — building agents that reliably control a real browser is the hardest "
            "unsolved problem in making agentic AI actually useful. I want to work on the "
            "orchestration and reliability infrastructure that makes that possible at scale."
        ),
        "highlight": (
            "I've built multi-agent LLM systems with LangChain/LangGraph, RAG pipelines "
            "with semantic memory and schema-validated queries, and shipped a conversational "
            "analytics platform that cut expert decision time 50-60% — the orchestration "
            "and eval patterns browser agents live or die on"
        ),
        "founders": [
            {"first": "Magnus",  "last": "Mueller",  "email": "magnus@browser-use.com", "linkedin": "https://www.linkedin.com/in/magnus-mueller"},
            {"first": "Gregor",  "last": "Zunic",    "email": "gregor@browser-use.com", "linkedin": "https://linkedin.com/in/gregorzunic"},
        ],
    },
    {
        "slug": "bland-ai", "name": "Bland AI", "batch": "S23",
        "domain": "bland.ai",
        "one_liner": "The enterprise platform for AI phone calls",
        "role": "AI / ML Engineer", "visa": "Will Sponsor",
        "interest": (
            "Enterprise AI phone calling is one of the hardest ML products to get right — "
            "latency, voice quality, reliability, and safety all have to be solved "
            "simultaneously under real production load. That kind of technically demanding, "
            "latency-critical ML problem is exactly what I want to work on."
        ),
        "highlight": (
            "I've deployed real-time NLP inference pipelines (WhisperX, BioBERT), built "
            "LLM orchestration systems with sub-second latency on AWS, and fine-tuned "
            "and evaluated language models end to end — the speech and language stack "
            "that voice AI runs on"
        ),
        "founders": [
            {"first": "Isaiah",  "last": "Granet", "email": "", "linkedin": "https://linkedin.com/in/isaiah-n-granet"},
            {"first": "Sobhan",  "last": "Nejad",  "email": "sobhan@bland.com", "linkedin": "https://linkedin.com/in/sobhan-nejad-796129133"},
        ],
    },
    {
        "slug": "theorem-2", "name": "Theorem", "batch": "P25",
        "domain": "theorem.ai",
        "one_liner": "Program verification so even your systems engineers can vibecode",
        "role": "ML Research Engineer", "visa": "Will Sponsor",
        "interest": (
            "Combining formal verification with AI to make verified code accessible to "
            "all engineers is a genuinely new research frontier — not just improving models "
            "but proving they produce correct programs. The ML Research Engineer role is "
            "exactly the applied-research-meets-production work I want to go deeper on."
        ),
        "highlight": (
            "I've built production LLM/RAG systems, run fine-tuning and evaluation "
            "pipelines (LangChain, LangGraph, MLflow), and published research with "
            "quantitative rigour — both the applied ML engineering and the 'prove it "
            "works' mindset that Theorem's research culture demands"
        ),
        "founders": [
            {"first": "Rajashree", "last": "Agrawal", "email": "rajashree@theoremlabs.com", "linkedin": "https://www.linkedin.com/in/rajashreeagrawal/"},
            {"first": "Jason",     "last": "Gross",   "email": "jason@theoremlabs.com", "linkedin": "https://www.linkedin.com/in/jason-gross-86b72125/"},
        ],
    },
    {
        "slug": "deepaware-ai", "name": "DeepAware AI", "batch": "S25",
        "domain": "deepaware.ai",
        "one_liner": "Full-stack platform for physical AI — hardware, data, and training",
        "role": "AI/ML Engineer", "visa": "Will Sponsor",
        "interest": (
            "Building the full stack for physical AI — robots, RL environments, "
            "teleoperation data, model training — is the most end-to-end ML engineering "
            "challenge there is. I want to work on the data pipelines and training "
            "infrastructure that make physical AI actually deployable."
        ),
        "highlight": (
            "I've built real-time scoring pipelines (R²=0.88 on 1M+ records), "
            "trained and deployed models on AWS SageMaker with MLflow tracking, and "
            "engineered data pipelines for production ML — the performance and reliability "
            "discipline that robotics and physical AI demands"
        ),
        "founders": [
            {"first": "Jerry", "last": "Huang", "email": "jerry@roboticscenter.ai", "linkedin": "https://www.linkedin.com/in/jerryh01/"},
            {"first": "Stela", "last": "Tong",  "email": "", "linkedin": "https://www.linkedin.com/in/stela-tong-a2583110b/"},
        ],
    },
    {
        "slug": "david-ai", "name": "David AI", "batch": "S24",
        "domain": "getdavid.ai",
        "one_liner": "The first audio data research company — R&D-grade datasets for AI labs",
        "role": "Software Engineer, Machine Learning Infrastructure", "visa": "Will Sponsor",
        "interest": (
            "Audio data is the most underinvested frontier in AI training — most labs "
            "focus on text and vision but audio data quality is what's bottlenecking the "
            "next generation of speech models. Building R&D-grade audio datasets with the "
            "same rigour applied to models is exactly the kind of high-impact data "
            "infrastructure work I want to do."
        ),
        "highlight": (
            "I've built production data pipelines and ML platforms for healthcare — "
            "including a clinical NLP system that processed 1M+ patient records with "
            "HIPAA-grade quality controls and a Text-to-SQL analytics layer used by 12K+ "
            "professionals — the data-quality rigour and ML platform engineering that "
            "audio data research demands"
        ),
        "founders": [
            {"first": "Tomer", "last": "Cohen", "email": "tomer@withdavid.ai", "linkedin": "https://www.linkedin.com/in/cohen-tomer/"},
            {"first": "Ben",   "last": "Wiley", "email": "ben@withdavid.ai", "linkedin": "https://www.linkedin.com/in/benwileymn"},
        ],
    },
    {
        "slug": "sapling-ai", "name": "Sapling.ai", "batch": "W19",
        "domain": "sapling.ai",
        "one_liner": "Language model API and SDK for enterprise customer-facing applications",
        "role": "Machine Learning Engineer", "visa": "Will Sponsor",
        "interest": (
            "Sapling's focus on making language models genuinely useful in enterprise "
            "customer-facing workflows — CRM integration, real-time response suggestions, "
            "accurate grammar and style — is exactly the applied NLP problem space I find "
            "most compelling. Getting LLMs right in production is harder than it looks, "
            "and I want to work on the engineering that makes that reliable."
        ),
        "highlight": (
            "I've built and deployed NLP pipelines end to end — BioBERT, WhisperX, "
            "text classification, named entity recognition, Text-to-SQL RAG over 1M+ "
            "records — and shipped them to production on AWS with MLflow and FastAPI. "
            "That's the applied NLP engineering stack Sapling runs on"
        ),
        "founders": [
            {"first": "Ziang", "last": "Xie", "email": "ziang@sapling.ai", "linkedin": ""},
        ],
    },
    {
        "slug": "vooma", "name": "Vooma", "batch": "W23",
        "domain": "vooma.com",
        "one_liner": "AI back-office automation platform for logistics",
        "role": "AI Software Engineer", "visa": "Will Sponsor",
        "interest": (
            "Logistics back-office is one of the highest-leverage applications of AI — "
            "the workflows are complex, the data is messy, and the ROI from automation is "
            "immediate and measurable. Building the AI software engineer that tackles "
            "freight quoting, load tendering, and dispatch is exactly the kind of applied "
            "LLM-plus-data-engineering problem I want to work on."
        ),
        "highlight": (
            "I've shipped LLM-powered automation platforms with multi-agent orchestration "
            "and audit-ready logging, modernised legacy data pipelines into cloud "
            "architectures (cutting manual processing 45%), and delivered $800K-$1M in "
            "annual savings from automated workflow systems — directly applicable to "
            "logistics automation"
        ),
        "founders": [
            {"first": "Jesse", "last": "Buckingham", "email": "jesse@vooma.ai", "linkedin": "https://www.linkedin.com/in/jesse-buckingham-79649a26/"},
            {"first": "Mike",  "last": "Carter",     "email": "mike@vooma.ai", "linkedin": "https://www.linkedin.com/in/mike-carter-connect/"},
        ],
    },
    {
        "slug": "closure", "name": "Closure", "batch": "W25",
        "domain": "closure.ai",
        "one_liner": "AI platform for law enforcement to close cases faster",
        "role": "Founding AI Engineer", "visa": "Will Sponsor",
        "interest": (
            "Helping law enforcement close cases faster with AI is one of the clearest "
            "high-stakes applications I've seen — accuracy and explainability aren't "
            "optional, and hallucinations have real consequences. Building AI that handles "
            "evidence, case notes, and investigative data responsibly is exactly the kind "
            "of rigorous, mission-critical LLM engineering I want to do."
        ),
        "highlight": (
            "I've built production LLM systems with schema-validated outputs, audit-ready "
            "logging, and HIPAA-grade compliance standards — plus multi-agent orchestration "
            "platforms with semantic memory and structured retrieval. The same rigorous, "
            "explainability-first engineering that law enforcement AI demands"
        ),
        "founders": [
            {"first": "Gilad",  "last": "Levy",     "email": "gilad@closure-intel.com", "linkedin": "https://www.linkedin.com/in/gilad-levy/"},
            {"first": "Aaron",  "last": "Zelinger", "email": "aaron@closure-intel.com", "linkedin": "https://www.linkedin.com/in/aaron-zelinger/"},
        ],
    },
]


# ── Apollo API email lookup ─────────────────────────────────────────────────────
def fetch_apollo_email(first: str, last: str, company: str, domain: str, api_key: str) -> str:
    """Query Apollo People Match API for a verified email. Returns '' if not found."""
    url = "https://api.apollo.io/api/v1/people/match"
    payload = json.dumps({
        "first_name": first,
        "last_name": last,
        "organization_name": company,
        "domain": domain,
        "reveal_personal_emails": False,
    }).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "X-Api-Key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            person = data.get("person") or {}
            return person.get("email") or ""
    except Exception as e:
        print(f"  Apollo API error for {first} {last}: {e}")
        return ""


def cmd_fetch_emails():
    """--fetch-emails: hit Apollo API for every founder and print results."""
    import dotenv
    dotenv.load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
    api_key = os.environ.get("APOLLO_API_KEY", "").strip()
    if not api_key:
        print("ERROR: APOLLO_API_KEY is not set in .env")
        print("Add it: APOLLO_API_KEY=your_key_here  (free tier at apollo.io gives 150 credits/mo)")
        sys.exit(1)

    print("Querying Apollo API for all founders...")
    print("=" * 70)
    for c in COMPANIES:
        for fdr in c["founders"]:
            email = fetch_apollo_email(fdr["first"], fdr["last"], c["name"], c["domain"], api_key)
            status = email if email else "NOT FOUND — check Apollo extension on LinkedIn"
            print(f"  {c['slug']:16} {fdr['first']:12} {fdr['last']:15} -> {status}")
    print("=" * 70)
    print("Copy verified emails into the COMPANIES list above, then run --draft.")


# ── Email builder ───────────────────────────────────────────────────────────────
def guess_email(first: str, domain: str) -> str:
    f = unicodedata.normalize("NFKD", first).encode("ascii", "ignore").decode().lower().strip()
    return f"{f}@{domain}"


def build_all(allow_empty_emails=False):
    rows = []
    for c in COMPANIES:
        for fdr in c["founders"]:
            email = fdr.get("email", "").strip()
            if not email:
                if not allow_empty_emails:
                    continue  # skip until email is filled
                email = f"VERIFY@{c['domain']}"  # placeholder for preview
            person = {"first_name": fdr["first"], "email": email}
            msg = build_yc_founder_message(
                person, c["name"], c["role"],
                interest=c["interest"], highlight=c["highlight"],
            )
            rows.append({
                "company": c["name"], "slug": c["slug"], "role": c["role"],
                "visa": c["visa"], "name": f"{fdr['first']} {fdr['last']}",
                "first": fdr["first"], "email": email, "linkedin": fdr.get("linkedin", ""),
                "subject": msg["subject"], "body": msg["body"],
            })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft",        action="store_true", help="create Gmail drafts")
    ap.add_argument("--fetch-emails", action="store_true", help="look up founder emails via Apollo API")
    ap.add_argument("--only",         default="", help="comma-separated slugs to limit to")
    args = ap.parse_args()

    if args.fetch_emails:
        cmd_fetch_emails()
        return

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    # In preview mode allow empty emails so you can review content
    rows = [r for r in build_all(allow_empty_emails=not args.draft) if not only or r["slug"] in only]

    if not rows and args.draft:
        print("No founders have emails filled in yet.")
        print("Run:  python yc/yc_batch2.py --fetch-emails   (needs APOLLO_API_KEY in .env)")
        print("Or open each founder's LinkedIn in Chrome and copy from Apollo extension.")
        return

    for i, r in enumerate(rows, 1):
        print("=" * 78)
        print(f"[{i:>2}] {r['company']} ({r['slug']}) - {r['role']}  | visa: {r['visa']}")
        print(f"     To: {r['name']} <{r['email']}>  {r['linkedin']}")
        print(f"     Subject: {r['subject']}")
        print("-" * 78)
        print(r["body"])
        print()

    if not args.draft:
        filled  = sum(1 for c in COMPANIES for f in c["founders"] if f.get("email","").strip())
        total   = sum(len(c["founders"]) for c in COMPANIES)
        print("=" * 78)
        print(f"Founders: {len(rows)} previewed | emails filled: {filled}/{total}")
        print("Preview only. Run --fetch-emails to populate emails, then --draft to create drafts.")
        return

    # ── Draft mode ──────────────────────────────────────────────────────────────
    init_outreach_db()
    pending, skipped = [], 0
    for r in rows:
        cid = upsert_contact({
            "full_name": r["name"], "first_name": r["first"], "email": r["email"],
            "company": r["company"], "kind": "founder",
            "linkedin_url": r["linkedin"], "source": "yc", "title": "Founder",
        })
        if already_contacted(cid, r["company"], r["role"], "email"):
            skipped += 1
            continue
        r["_cid"] = cid
        pending.append(r)

    made, failed = 0, 0
    if pending:
        results = create_drafts([{"to": r["email"], "subject": r["subject"], "body": r["body"]}
                                 for r in pending])
        for r, (ok, detail) in zip(pending, results):
            if ok:
                add_draft(r["_cid"], r["company"], r["role"], "email",
                          r["subject"], r["body"], status="draft_created")
                print(f"  OK    {r['company']:16} {r['name']:22} {r['email']}")
                made += 1
            else:
                print(f"  FAIL  {r['company']:16} {r['name']:22} {r['email']}  ({detail})")
                failed += 1

    print("=" * 78)
    print(f"Founders: {len(rows)} across {len({r['slug'] for r in rows})} companies")
    print(f"Drafts created: {made} | already existed (skipped): {skipped} | failed: {failed}")
    print("Open Gmail -> Drafts to review and send.")


if __name__ == "__main__":
    main()
