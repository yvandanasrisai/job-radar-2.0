import os
import re
import sys
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(dotenv_path=r"C:\JobRadar\.env")

# llm.py lives at the project root; web_app.py/optimize.py only put
# resume_optimizer/ on sys.path, so ensure the root is importable too.
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
try:
    from llm import log_spend, HAIKU
except ImportError:
    HAIKU = "claude-haiku-4-5"
    def log_spend(*a, **k):   # pragma: no cover — spend logging is best-effort
        pass

RESUME_MAP = {
    "data_scientist":            r"C:\JobRadar\resumes\resume1.txt",
    "ml_engineer":               r"C:\JobRadar\resumes\resume2.txt",
    "ai_engineer":               r"C:\JobRadar\resumes\resume3.txt",
    "applied_scientist":         r"C:\JobRadar\resumes\resume4.txt",
    "data_engineer":             r"C:\JobRadar\resumes\resume5.txt",
    "data_analyst":              r"C:\JobRadar\resumes\resume6.txt",
    "healthcare_data_scientist": r"C:\JobRadar\resumes\resume7.txt",
}

WARN_PLACEHOLDER: set = set()

_PROMPT = """Classify this job description into exactly one category. Reply with ONLY the category name, nothing else.

Categories:
- healthcare_data_scientist : data science role at a healthcare/pharma/insurance/clinical company (Humana, UHC, CVS, Optum, Cigna, etc.)
- applied_scientist         : titled "Applied Scientist" or "Research Scientist", or heavy research/experimentation focus
- ai_engineer               : GenAI, LLM, RAG, NLP engineering, AI platform, model API development
- ml_engineer               : MLOps, model deployment, serving infrastructure, feature stores, production ML pipelines
- data_engineer             : ETL, data pipelines, data platform, warehouse, Spark, Databricks, dbt primary focus
- data_analyst              : BI, reporting, dashboards, SQL analytics, Tableau/Power BI as primary responsibility
- data_scientist            : all other data science / predictive modeling / machine learning roles

JD (first 2000 chars):
{jd}"""


def _classify_offline(jd_text: str) -> str:
    """Keyword heuristic when Anthropic API is unavailable."""
    t = (jd_text or "").lower()
    healthcare = any(k in t for k in (
        "healthcare", "health care", "pharma", "clinical", "hospital",
        "humana", "optum", "cvs", "cigna", "unitedhealth", "payer"))
    if healthcare and any(k in t for k in ("data scientist", "machine learning", "ml ")):
        return "healthcare_data_scientist"
    if any(k in t for k in ("applied scientist", "research scientist")):
        return "applied_scientist"
    if any(k in t for k in ("business intelligence", "bi analyst", "data analyst",
                            "tableau", "power bi", "looker", "dashboard", "reporting")):
        return "data_analyst"
    if any(k in t for k in ("data engineer", "etl", "data pipeline", "dbt",
                            "data warehouse", "spark")):
        return "data_engineer"
    if any(k in t for k in ("mlops", "model deployment", "feature store",
                            "ml engineer", "machine learning engineer")):
        return "ml_engineer"
    if any(k in t for k in ("genai", "llm", "rag", "ai engineer", "nlp engineer",
                            "artificial intelligence engineer")):
        return "ai_engineer"
    return "data_scientist"


def classify_jd(jd_text: str) -> str:
    """Classify JD into a resume family. Falls back offline if API fails."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        return _classify_offline(jd_text)
    try:
        import anthropic
        client = anthropic.Anthropic()
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=20,
            messages=[{"role": "user", "content": _PROMPT.format(jd=jd_text[:2000])}],
        )
        log_spend(HAIKU, "resume_classify_jd",
                 response.usage.input_tokens, response.usage.output_tokens)
        category = response.content[0].text.strip().lower()
        return category if category in RESUME_MAP else "data_scientist"
    except Exception:
        return _classify_offline(jd_text)
