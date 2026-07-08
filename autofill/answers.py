"""Answer engine: profile.json answer bank + Haiku for free-text questions.

`answer_for(label, options=None)` handles standard fields deterministically
(fuzzy label match, rapidfuzz). `free_text_answer(question, jd, company)` is
the LLM path for essay boxes; humanized per style.STYLE_RULES, never fabricates.
"""
import json
import re
from datetime import datetime

from rapidfuzz import fuzz

from autofill import style

PROFILE_PATH = r"C:\JobRadar\profile.json"
_MATCH_THRESHOLD = 85
FREE_TEXT_MAX_WORDS = 120

with open(PROFILE_PATH, encoding="utf-8") as _f:
    PROFILE = json.load(_f)

_P = PROFILE["personal"]
_ADDR = _P["address"]
_EEO = PROFILE["eeo_demographics"]
_AUTH = PROFILE["work_authorization"]
_APP = PROFILE.get("application_answers", {})


def _yn(key: str) -> list[str]:
    """Yes/No candidates from application_answers; [] if unset (never guess)."""
    v = _APP.get(key)
    if v is None:
        return []
    return ["Yes"] if v else ["No"]


def _val(key: str) -> list[str]:
    v = _APP.get(key)
    return [str(v)] if v is not None else []


def _years_of_experience() -> str:
    months = 0
    for exp in PROFILE.get("experience", []):
        try:
            start = datetime.strptime(exp["start"], "%Y-%m")
            end = (datetime.strptime(exp["end"], "%Y-%m")
                   if exp.get("end") else datetime.now())
            months += max(0, (end.year - start.year) * 12 + end.month - start.month)
        except Exception:
            continue
    return str(round(months / 12))


def _worked_here_before(company: str | None) -> str:
    if company:
        for exp in PROFILE.get("experience", []):
            if fuzz.token_set_ratio(company.lower(),
                                    exp["company"].lower()) >= 90:
                return "Yes"
    return "No"


# rule = (label patterns, candidate answers in preference order).
# Candidates are tried against `options` when a dropdown/radio is present;
# without options the first candidate is the literal answer.
def _rules(company: str | None) -> list[tuple[list[str], list[str]]]:
    return [
        (["first name", "given name", "legal first name"], [_P["first_name"]]),
        (["last name", "family name", "surname"], [_P["last_name"]]),
        (["full name", "your name", "legal name", "name"], [_P["full_name"]]),
        (["preferred name"], [_P["first_name"]]),
        (["email", "email address", "e-mail"], [_P["email"]]),
        (["phone", "phone number", "mobile number", "cell phone"], [_P["phone"]]),
        (["linkedin", "linkedin profile", "linkedin url"], [_P["linkedin"]]),
        (["website", "portfolio", "personal site"], [_P["linkedin"]]),
        (["street address", "address line 1", "address"], [_ADDR["street"]]),
        (["city", "current city"], [_ADDR["city"]]),
        (["state", "province", "state/province"], [_ADDR["state"]]),
        (["zip", "zip code", "postal code"], [_ADDR["zip"]]),
        (["country"], [_ADDR["country"]]),
        (["current location", "location city", "where are you located",
          "where do you currently live"],
         [f"{_ADDR['city']}, {_ADDR['state']}"]),
        # work authorization
        (["authorized to work in the united states", "legally authorized to work",
          "work authorization", "eligible to work in the us",
          "right to work"],
         ["Yes"] if _AUTH["authorized_to_work_us"] else ["No"]),
        (["require sponsorship", "need sponsorship", "visa sponsorship",
          "now or in the future require sponsorship",
          "require visa sponsorship now or in the future",
          "sponsorship for employment", "employment visa",
          "require an employment visa or sponsorship",
          "sponsorship of any kind"],
         ["No"] if not _AUTH["requires_sponsorship_now_or_future"] else ["Yes"]),
        # EEO / demographics
        (["gender", "gender identity"], [_EEO["gender"]]),
        (["race", "ethnicity", "race/ethnicity", "racial background"],
         [_EEO["race"], f"{_EEO['race']} (Not Hispanic or Latino)"]),
        (["hispanic or latino", "hispanic/latino", "are you hispanic"],
         ["No"] if not _EEO["hispanic_or_latino"] else ["Yes"]),
        (["veteran status", "protected veteran", "are you a veteran"],
         (["I am not a protected veteran", "No"]
          if not _EEO["veteran"] else ["I am a protected veteran", "Yes"])),
        (["disability status", "do you have a disability", "disability"],
         (["No, I do not have a disability", "No", "I do not have a disability"]
          if not _EEO["disability"] else ["Yes, I have a disability", "Yes"])),
        (["sexual orientation"], [_EEO["sexual_orientation"]]),
        (["lgbtq"], ["No"] if not _EEO.get("lgbtq") else ["Yes"]),
        # common screeners
        (["years of experience", "how many years of experience",
          "years of relevant experience", "years of professional experience"],
         [_years_of_experience()]),
        (["highest level of education", "education level",
          "highest degree"],
         ["Master's Degree", "Master's", "Graduate degree"]),
        (["over 18", "at least 18 years", "18 years of age or older"], ["Yes"]),
        (["willing to relocate", "open to relocation"], ["Yes"]),
        (["previously worked", "ever worked for", "former employee",
          "worked at this company before"],
         [_worked_here_before(company)]),
        (["when can you start", "earliest start date", "start date",
          "availability to start", "available to start"],
         [_APP.get("earliest_start_date", "Immediately")]),
        (["notice period", "length of notice"],
         [_APP.get("notice_period", "Immediately available")]),
        (["how did you hear", "how did you find", "referral source"],
         ["Job board", "Company website", "Other"]),
        (["background check", "consent to a background check"],
         _yn("agree_background_check")),
        # ── compensation ──
        (["salary expectation", "salary expectations", "desired salary",
          "expected compensation", "compensation expectation",
          "compensation expectations", "desired compensation",
          "expected salary", "salary requirement", "salary requirements",
          "desired total compensation", "base salary", "desired pay",
          "pay expectation", "pay expectations", "expected annual salary",
          "compensation range"],
         _val("desired_compensation")),
        # ── employment history screeners ──
        (["current employer", "current company", "present employer",
          "who is your current employer", "most recent employer",
          "current or most recent employer", "current or most recent company"],
         _val("current_employer") or _val("previous_employer")),
        (["current title", "current job title", "current position",
          "current role", "most recent title", "most recent job title",
          "current or most recent title", "current or most recent role"],
         _val("current_title") or _val("previous_title")),
        (["previous employer", "last employer", "prior employer",
          "former employer", "previous company"],
         _val("previous_employer")),
        (["previous title", "previous job title", "previous role",
          "last job title", "prior title"],
         _val("previous_title")),
        # ── education details ──
        (["gpa", "grade point average"], _val("gpa")),
        (["graduation date", "expected graduation", "when did you graduate",
          "date of graduation"],
         _val("graduation_date")),
        (["field of study", "major", "degree major", "area of study",
          "discipline"],
         _val("field_of_study")),
        (["school", "university", "college attended", "institution",
          "school name"],
         [PROFILE["education"][0]["school"]]),
        (["degree", "degree type", "highest degree obtained"],
         [PROFILE["education"][0]["degree"], "Master's Degree", "Master's"]),
        # ── logistics / preferences ──
        (["willing to travel", "able to travel", "open to travel",
          "travel requirement", "comfortable with travel"],
         _yn("willing_to_travel")),
        (["percentage of travel", "travel percentage", "how much travel"],
         _val("travel_percentage_ok")),
        (["work remotely", "remote work", "open to remote"],
         _yn("open_to_remote")),
        (["work onsite", "on-site", "onsite work", "work in office",
          "commute to the office", "hybrid schedule", "hybrid work",
          "report to the office", "work from the office"],
         _yn("open_to_onsite")),
        (["work in a hybrid", "hybrid environment"], _yn("open_to_hybrid")),
        (["shift", "shift availability", "working hours", "work schedule"],
         _val("shift_availability")),
        # ── legal / compliance screeners ──
        (["security clearance", "active clearance",
          "government security clearance"],
         _yn("security_clearance")),
        (["worked for the government", "federal government employee",
          "government employment", "employed by any government"],
         _yn("worked_for_us_government")),
        (["relatives", "family members employed", "know anyone who works",
          "related to any employee", "family or friends employed"],
         _yn("relatives_at_company")),
        (["referred by", "employee referral", "were you referred"],
         _yn("referred_by_employee")),
        (["referral name", "name of referrer", "who referred you"],
         _val("referral_name")),
        (["drug test", "drug screening", "pre-employment screening"],
         _yn("agree_drug_test")),
        (["non-compete", "noncompete", "non compete",
          "restrictive covenant"],
         _yn("non_compete_agreement")),
        (["pronouns", "preferred pronouns"], _val("pronouns")),
        (["languages", "languages spoken", "language proficiency"],
         _val("languages")),
        # citizenship is a factual legal status — NEVER guessed; set
        # work_authorization.citizenship_status in profile.json to enable
        (["citizen", "citizenship", "citizenship status",
          "immigration status", "green card", "permanent resident"],
         ([str(_AUTH["citizenship_status"])]
          if _AUTH.get("citizenship_status") else [])),
    ]


def _norm(label: str) -> str:
    label = re.sub(r"[*✱]|\(optional\)|\(required\)", " ", label.lower())
    return re.sub(r"\s+", " ", label).strip(" :?")


def _pick_option(options: list[str], candidates: list[str]) -> str | None:
    """Best option for the preferred candidates (first candidate weighted)."""
    best, best_score = None, 0
    for rank, cand in enumerate(candidates):
        for opt in options:
            score = fuzz.token_set_ratio(cand.lower(), str(opt).lower())
            score -= rank * 2  # earlier candidates win ties
            if score > best_score:
                best, best_score = opt, score
    return best if best_score >= 70 else None


def answer_for(label: str, options: list[str] | None = None,
               company: str | None = None) -> str | None:
    """Deterministic answer for a standard field, or None (leave for review)."""
    if not label:
        return None
    norm = _norm(label)
    best_rule, best_score = None, 0
    for patterns, candidates in _rules(company):
        for pat in patterns:
            # whole-word substring beats fuzzy ("state" must not hit the
            # "...United States" inside a sponsorship question)
            m = re.search(rf"(?<![a-z]){re.escape(pat)}(?![a-z])", norm)
            if m:
                # question text leads the label; appended option text (dirty
                # extraction) trails it — early matches deserve the win
                score = 100 + len(pat) + (25 if m.start() < 10 else 0)
            else:
                score = fuzz.token_set_ratio(pat, norm)
            if score > best_score:
                best_rule, best_score = candidates, score
    if best_score >= _MATCH_THRESHOLD and best_rule:
        picked = (_pick_option([str(o) for o in options], best_rule)
                  if options else best_rule[0])
        if picked is not None:
            return picked
    # no profile rule matched: a required compliance/consent/willingness
    # confirmation phrased as Yes/No is answered affirmatively.
    if options:
        return infer_acknowledgment(label, options)
    return None


# A confirmation the candidate must affirm to stay in consideration —
# compliance / consent / willingness / ability phrased as a Yes/No choice.
# Genuine screeners (sponsorship, criminal history, etc.) are matched by
# _rules first; anything lacking these verbs still parks for review.
_ACK_RE = re.compile(
    r"\b(?:comply|acknowledge|consent|certify|willing|"
    r"i understand|i agree|do you agree|agree to|"
    r"are you able|able to|commit to|confirm that you|"
    r"please confirm|do you accept|accept the)\b", re.I)

_AFFIRMATIVE = {"yes", "agree", "i agree", "i confirm", "i acknowledge",
                "i understand", "i consent", "i certify", "i do", "true",
                "confirm", "accept", "i accept"}
_NEGATIVE = {"no", "i disagree", "i do not", "i don't", "decline", "false"}


def _is_affirmative(opt: str) -> bool:
    o = opt.strip().lower()
    return o in _AFFIRMATIVE or o.startswith("yes")


def _is_negative(opt: str) -> bool:
    o = opt.strip().lower()
    return o in _NEGATIVE or o.startswith("no")


def infer_acknowledgment(label: str, options: list[str]) -> str | None:
    """Affirmative option for a required compliance/consent confirmation, or
    None. Only fires for a genuine Yes/No pair, so free-text and multi-choice
    questions are never force-answered."""
    if not label or not options:
        return None
    if not _ACK_RE.search(label):
        return None
    aff = next((o for o in options if _is_affirmative(o)), None)
    if aff and any(_is_negative(o) for o in options):
        return aff
    return None


def infer_from_options(options: list[str]) -> str | None:
    """Recognize an unlabeled question by its option set (EEO radio groups on
    Lever render without a legend — the options themselves are unambiguous)."""
    low = {o.strip().lower() for o in options}
    joined = " ".join(low)
    if {"male", "female"} <= low or "decline to self-identify" in joined:
        if "male" in low:
            return _pick_option(options, [_EEO["gender"]])
    if "hispanic or latino" in low and len(low) > 2:  # race list
        return _pick_option(options,
                            [f"{_EEO['race']} (Not Hispanic or Latino)",
                             _EEO["race"]])
    if any("protected veteran" in o for o in low):
        return _pick_option(options,
                            ["I am not a protected veteran"]
                            if not _EEO["veteran"]
                            else ["I identify as a protected veteran"])
    if any("disability" in o for o in low):
        return _pick_option(options,
                            ["No, I do not have a disability", "No"]
                            if not _EEO["disability"]
                            else ["Yes, I have a disability", "Yes"])
    return None


def _profile_summary() -> str:
    lines = [f"{_P['full_name']}, {_ADDR['city']}, {_ADDR['state']}."]
    for exp in PROFILE.get("experience", []):
        end = exp.get("end") or "present"
        lines.append(f"- {exp['title']} at {exp['company']} "
                     f"({exp['start']} to {end}): "
                     + " ".join(exp.get("bullets", [])[:2]))
    for edu in PROFILE.get("education", []):
        lines.append(f"- {edu['degree']}, {edu['school']} "
                     f"({edu['start']} to {edu['end']})")
    certs = PROFILE.get("certifications")
    if certs:
        lines.append("Certifications: " + ", ".join(certs))
    return "\n".join(lines)


_FREE_TEXT_SYSTEM = f"""You write short answers to job-application questions on behalf of the candidate, using ONLY the facts in their profile. Never invent employers, projects, numbers, tools, or dates that are not in the profile. If the profile lacks a relevant fact, write around it rather than making one up.

{style.STYLE_RULES}

Answer in at most {FREE_TEXT_MAX_WORDS} words. Output only the answer text, no preamble."""


def free_text_answer(question: str, jd: str = "", company: str = "",
                     max_chars: int | None = None) -> str:
    """Humanized Haiku answer for an essay/cover-letter box (spend logged).

    max_chars: the field's maxlength when the form declares one — the answer
    targets ~85% of it and is hard-capped below it. Without one, stays under
    FREE_TEXT_MAX_WORDS words.
    """
    import llm
    limit_line = (f"Hard limit: the answer MUST be under {int(max_chars * 0.85)} "
                  f"characters." if max_chars else
                  f"Answer in at most {FREE_TEXT_MAX_WORDS} words.")
    system = _FREE_TEXT_SYSTEM + "\n" + limit_line
    user = (f"Company: {company or 'unknown'}\n"
            f"Question: {question}\n\n"
            f"Candidate profile:\n{_profile_summary()}\n\n"
            f"Job description (context):\n{(jd or '')[:2000]}")
    text = llm.call(system, user, max_tokens=400,
                    purpose="autofill_freetext").strip()
    violations = style.lint(text)
    if violations:
        retry = llm.call(
            system,
            user + "\n\nYour previous draft broke these style rules: "
            + "; ".join(violations) + "\nRewrite it without them.",
            max_tokens=400, purpose="autofill_freetext_retry").strip()
        text = retry if not style.lint(retry) else style.scrub(retry)
    words = text.split()
    if len(words) > FREE_TEXT_MAX_WORDS:
        text = " ".join(words[:FREE_TEXT_MAX_WORDS]).rstrip(",;") + "."
    if max_chars and len(text) > max_chars - 5:
        # cut at the last full sentence that fits
        cut = text[:max_chars - 5]
        dot = cut.rfind(". ")
        text = (cut[:dot + 1] if dot > 40 else cut.rstrip(",; ") + ".")
    return text
