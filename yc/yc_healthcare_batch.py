"""
YC healthcare/AI outreach batch — top 10 companies discovered 2026-06-28 via the
logged-in workatastartup.com semantic search (healthcare-weighted), starting with
the Vector Legal recommendation the user loved.

Each company has REAL founder names + LinkedIn pulled from the YC company page
(rawCompany.founders). YC does not expose founder emails, so we derive the most
likely pattern `{first}@{domain}` (the near-universal convention at <25-person
startups) and create a Gmail DRAFT per founder for the user to review/verify/send.

Run:
    python yc/yc_healthcare_batch.py            # preview every drafted email (no send)
    python yc/yc_healthcare_batch.py --draft    # create Gmail drafts for all founders
    python yc/yc_healthcare_batch.py --draft --only datrics,clara   # subset by slug
"""
import sys, os, argparse, unicodedata

# Windows consoles default to cp1252 and crash on emoji/em-dash in print().
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.templates import build_yc_founder_message
from outreach.gmail_draft import create_draft, create_drafts
from outreach.outreach_db import init_outreach_db, upsert_contact, add_draft, already_contacted

# ── The 10 companies (real data scraped from YC, healthcare-weighted) ──────────
# role        = the specific open role Vandana would target
# interest    = curated "why I'm interested in THIS company+role" paragraph
# highlight   = curated "On my background:" sentence (her strongest matching proof)
COMPANIES = [
    {
        "slug": "vector-legal", "name": "Vector Legal", "batch": "W26",
        "domain": "vectorlegal.com", "one_liner": "A premier AI-native law firm & legal operating system for startups",
        "role": "Founding AI Engineer", "visa": "Will sponsor",
        "interest": ("What drew me to Vector Legal is that you're rebuilding the law firm itself around "
                     "AI rather than bolting a chatbot onto legacy workflows — building the LLM systems "
                     "that make a legal operating system actually reliable is exactly the work I want to do."),
        "highlight": ("most recently I built an LLM-powered conversational analytics platform with multi-agent "
                      "orchestration, schema-validated queries and audit-ready logging that cut expert decision "
                      "time 50-60% — the same retrieval-plus-guardrails patterns a legal OS lives or dies on"),
        "founders": [
            {"first": "Mitch", "last": "Duncombe", "linkedin": "https://www.linkedin.com/in/mitchellduncombe/"},
            {"first": "Keenan", "last": "Venuti", "linkedin": "https://www.linkedin.com/in/keenan-venuti-in/"},
        ],
    },
    {
        "slug": "datrics", "name": "Datrics", "batch": "W21",
        "domain": "datrics.ai", "one_liner": "Generative AI healthcare coding automation",
        "role": "AI Engineer", "visa": "No (role marked no-sponsorship — worth confirming)",
        "interest": ("Datrics is almost exactly the problem I've already built for — generative AI for "
                     "healthcare coding. I want to work on automating medical coding because I've seen "
                     "first-hand how much clinical and financial value is trapped in manual ICD-10/CPT work."),
        "highlight": ("I built an AI clinical-documentation tool (WhisperX, BioBERT, FHIR) that auto-generates "
                      "SOAP notes and predicts ICD-10/CPT codes — improving claims accuracy 30% and cutting "
                      "documentation effort 65% — plus a Text-to-SQL RAG system over 1M+ claims records"),
        "founders": [
            {"first": "Kirill", "last": "Kirykov", "linkedin": "https://www.linkedin.com/in/kirill-kirikov-96507425"},
            {"first": "Volodymyr", "last": "Sofinskyi", "linkedin": "https://www.linkedin.com/in/volodymyr-sofinskyi/"},
            {"first": "Anton", "last": "Vaisburd", "linkedin": "https://www.linkedin.com/in/vaisburd/"},
        ],
    },
    {
        "slug": "clara-2", "name": "Clara", "batch": "P26",
        "domain": "askclara.com", "one_liner": "AI primary care doctor",
        "role": "Founding AI Engineer (Healthcare)", "visa": "Possible",
        "interest": ("An AI primary care doctor is the kind of thing I got into healthcare data science to "
                     "build. In a Humana case competition I analysed 3M+ patient records and found 60K+ people "
                     "with no primary-care provider — Clara is attacking exactly that access gap, at scale."),
        "highlight": ("I've deployed a real-time scoring pipeline on 1M+ patient records (R²=0.88) serving 12K+ "
                      "clinicians via FastAPI/MLflow, and built clinical NLP that turns patient encounters into "
                      "structured SOAP notes and ICD-10/CPT codes — all to HIPAA-grade standards"),
        "founders": [
            {"first": "Zeeshan", "last": "Ahmed", "linkedin": "https://www.linkedin.com/in/zeeshan1293/"},
            {"first": "George", "last": "Favvas", "linkedin": "https://www.linkedin.com/in/georgefavvas"},
            {"first": "Caitlin", "last": "Swift", "linkedin": "https://linkedin.com/in/caitlin-swift"},
        ],
    },
    {
        "slug": "planbase", "name": "Planbase", "batch": "S24",
        "domain": "joinplanbase.com", "one_liner": "AI workforce management for healthcare",
        "role": "Founding Engineer", "visa": "Will sponsor",
        "interest": ("Healthcare runs on its staff, and getting workforce management right is one of the "
                     "highest-leverage, least-glamorous problems in the system. Planbase tackling it with AI "
                     "is the kind of operational impact I find genuinely motivating."),
        "highlight": ("at Accenture's life-sciences practice I modernised legacy clinical workflows into "
                      "cloud data pipelines (cutting manual processing 45%) and shipped patient/provider "
                      "segmentation and forecasting models into production on AWS"),
        "founders": [
            {"first": "Jack", "last": "Light", "linkedin": "https://www.linkedin.com/in/jd-light/"},
            {"first": "Joe", "last": "Shearman", "linkedin": "https://www.linkedin.com/in/joeshearman/"},
        ],
    },
    {
        "slug": "andy-ai", "name": "Andy AI", "batch": "W24",
        "domain": "with-andy.com", "one_liner": "Faster clinical documentation for home health nurses",
        "role": "Founding Engineer - Healthcare AI", "visa": "Possible",
        "interest": ("This one stopped me — I've literally built the thing Andy is building. Faster clinical "
                     "documentation for nurses is the exact problem my clinical-documentation assistant tackled, "
                     "and I'd love to take that work to production for home health, where the burden is worst."),
        "highlight": ("I built an AI documentation assistant (WhisperX, BioBERT, FHIR, HIPAA-compliant) that "
                      "transcribes clinician-patient encounters, auto-generates SOAP notes and predicts "
                      "ICD-10/CPT codes — cutting documentation effort 65% and lifting claims accuracy 30%"),
        "founders": [
            {"first": "Tiantian", "last": "Zha", "linkedin": "https://linkedin.com/in/tiantianzha"},
        ],
    },
    {
        "slug": "delfino-ai", "name": "Delfino AI", "batch": "S22",
        "domain": "delfino.ai", "one_liner": "Generative AI for administrative automation in healthcare",
        "role": "Founding AI Engineer", "visa": "Will sponsor",
        "interest": ("Healthcare's administrative load is where GenAI can pay for itself fastest, and Delfino "
                     "is aimed right at it. Automating claims and back-office workflows with LLMs is exactly "
                     "the kind of measurable, high-ROI work I've been doing."),
        "highlight": ("I built a Text-to-SQL RAG system over 1M+ healthcare claims records with SHAP "
                      "explainability that enabled self-serve analytics for 12K+ clinical staff, and an LLM "
                      "platform that delivered $800K-$1M in annual savings"),
        "founders": [
            {"first": "Kimberly", "last": "McManus", "linkedin": "http://www.linkedin.com/in/kimberly-mcmanus-phd-5384293a"},
            {"first": "Sneh", "last": "Patel", "linkedin": "https://www.linkedin.com/in/snehpatel1/"},
        ],
    },
    {
        "slug": "isono-health", "name": "iSono Health", "batch": "W16",
        "domain": "isonohealth.com", "one_liner": "AI-powered platform for accessible, personalized breast health",
        "role": "Computer Vision / Deep Learning Scientist", "visa": "Will sponsor",
        "interest": ("Making breast-health screening accessible with AI imaging is a mission worth building for. "
                     "I'd be moving into medical imaging from clinical/claims ML, but the rigor — model "
                     "validation, explainability, regulated deployment — is exactly what I've practiced."),
        "highlight": ("I've trained and validated ML models (PyTorch/TensorFlow) and deployed real-time scoring "
                      "on 1M+ patient records at R²=0.88, with SHAP explainability and model-validation/backtesting "
                      "discipline built for healthcare-grade reliability"),
        "founders": [
            {"first": "Shadi", "last": "Saberi", "linkedin": "http://www.linkedin.com/in/ssaberig"},
        ],
    },
    {
        "slug": "inito", "name": "Inito", "batch": "W19",
        "domain": "inito.com", "one_liner": "Better self-care with at-home hormone tracking",
        "role": "Machine Learning Engineer", "visa": "Will sponsor",
        "interest": ("Putting clinically meaningful hormone tracking in people's hands at home is a beautiful "
                     "application of ML to real physiology. Turning noisy biological signals into decisions "
                     "people can trust is the kind of modeling problem I enjoy most."),
        "highlight": ("I've built classification, time-series and forecasting models end to end and deployed "
                      "them to production on AWS SageMaker with MLflow tracking and sub-second real-time scoring "
                      "on 1M+ records"),
        "founders": [
            {"first": "Varun", "last": "AV", "linkedin": "https://www.linkedin.com/pub/varun-av/3/a9a/552"},
            {"first": "Aayush", "last": "Rai", "linkedin": "https://in.linkedin.com/in/aayush-rai-b2034a9"},
        ],
    },
    {
        "slug": "relace", "name": "Relace", "batch": "W23",
        "domain": "relace.ai", "one_liner": "Models and infrastructure for coding agents",
        "role": "Machine Learning Scientist", "visa": "Will sponsor",
        "interest": ("Coding agents are only as good as the models and retrieval behind them, and that infra "
                     "layer is where I like to work. Building and evaluating models that make agents reliable "
                     "is exactly the kind of applied-research problem I want to go deeper on."),
        "highlight": ("I've built RAG and multi-agent LLM systems with fine-tuning, evaluation and LLMOps "
                      "(LangChain, LangGraph, vector DBs), and shipped a multi-agent platform with semantic "
                      "memory and schema-validated queries into production"),
        "founders": [
            {"first": "Eitan", "last": "Borgnia", "linkedin": "https://www.linkedin.com/in/eitan-borgnia/"},
            {"first": "Preston", "last": "Zhou", "linkedin": ""},
        ],
    },
    {
        "slug": "deepgrove", "name": "DeepGrove", "batch": "S25",
        "domain": "deepgrove.ai", "one_liner": "Frontier intelligence on any device",
        "role": "ML Technical Staff", "visa": "Possible",
        "interest": ("Getting frontier models to run efficiently on-device is one of the most interesting "
                     "constraints in ML right now. I'd love to work on the model fine-tuning, evaluation and "
                     "optimization that makes that possible."),
        "highlight": ("I've fine-tuned and evaluated LLMs and built production GenAI systems with MLflow, "
                      "Docker and FastAPI, plus real-time scoring pipelines with sub-second latency — the "
                      "model-efficiency and deployment discipline on-device work demands"),
        "founders": [
            {"first": "Shayaan", "last": "Emran", "linkedin": ""},
            {"first": "Edward", "last": "Zhang", "linkedin": ""},
        ],
    },
]


def guess_email(first: str, domain: str) -> str:
    """Most likely founder address at a small startup: first@domain (lowercased, ascii)."""
    f = unicodedata.normalize("NFKD", first).encode("ascii", "ignore").decode().lower().strip()
    return f"{f}@{domain}"


def build_all():
    rows = []
    for c in COMPANIES:
        for fdr in c["founders"]:
            email = guess_email(fdr["first"], c["domain"])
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
    ap.add_argument("--draft", action="store_true", help="create Gmail drafts (default: preview only)")
    ap.add_argument("--only", default="", help="comma-separated slugs to limit to")
    args = ap.parse_args()

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    rows = [r for r in build_all() if not only or r["slug"] in only]

    if args.draft:
        init_outreach_db()

    for i, r in enumerate(rows, 1):
        print("=" * 78)
        print(f"[{i:>2}] {r['company']} ({r['slug']}) - {r['role']}   | visa: {r['visa']}")
        print(f"     To: {r['name']} <{r['email']}>   {r['linkedin']}")
        print(f"     Subject: {r['subject']}")
        print("-" * 78)
        print(r["body"])
        print()

    if not args.draft:
        print("=" * 78)
        print(f"Founders: {len(rows)} across {len({r['slug'] for r in rows})} companies")
        print("Preview only. Re-run with --draft to create the Gmail drafts.")
        return

    # ── Draft mode: dedup first, then create all pending drafts in ONE IMAP session ──
    pending = []
    skipped = 0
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
                print(f"  OK    {r['company']:14} {r['name']:22} {r['email']}")
                made += 1
            else:
                print(f"  FAIL  {r['company']:14} {r['name']:22} {r['email']}  ({detail})")
                failed += 1

    print("=" * 78)
    print(f"Founders: {len(rows)} across {len({r['slug'] for r in rows})} companies")
    print(f"Drafts created: {made} | already existed (skipped): {skipped} | failed: {failed}")
    print("Open Gmail -> Drafts to review, verify the guessed addresses, and send.")


if __name__ == "__main__":
    main()
