"""Answer engine: profile.json answer bank + Haiku for free-text questions.

`answer_for(label, options=None)` handles standard fields deterministically
(fuzzy label match, rapidfuzz). `free_text_answer(question, jd, company)` is
the LLM path for essay boxes; humanized per style.STYLE_RULES, never fabricates.
"""
import json
import os
import re
from datetime import datetime

from rapidfuzz import fuzz

from autofill import style

_DEBUG = os.getenv("AUTOFILL_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")


def _dbg(msg: str):
    if _DEBUG:
        try:
            print(f"[answers] {msg}", flush=True)
        except Exception:
            pass

PROFILE_PATH = r"C:\JobRadar\profile.json"
_MATCH_THRESHOLD = 85
_PICK_THRESHOLD = 85
FREE_TEXT_MAX_WORDS = 120
_SKILL_MATCH = 85

from autofill.profile_v2 import ensure_profile_v2

PROFILE = ensure_profile_v2(save=True)

_P = PROFILE["personal"]
_ADDR = _P["address"]
_EEO = PROFILE["eeo_demographics"]
_AUTH = PROFILE["work_authorization"]
_APP = PROFILE.get("application_answers", {})
_SCREENERS = PROFILE.get("screeners", {})
_SKILLS = PROFILE.get("skills", [])
_ESSAYS = PROFILE.get("essays", {})


def reload_profile():
    """Reload profile after tracker edits."""
    global PROFILE, _P, _ADDR, _EEO, _AUTH, _APP, _SCREENERS, _SKILLS, _ESSAYS
    PROFILE = ensure_profile_v2(save=False)
    _P = PROFILE["personal"]
    _ADDR = _P["address"]
    _EEO = PROFILE["eeo_demographics"]
    _AUTH = PROFILE["work_authorization"]
    _APP = PROFILE.get("application_answers", {})
    _SCREENERS = PROFILE.get("screeners", {})
    _SKILLS = PROFILE.get("skills", [])
    _ESSAYS = PROFILE.get("essays", {})


def _linkedin_url() -> str:
    urls = _P.get("urls") or {}
    return urls.get("linkedin") or _P.get("linkedin") or ""


def _github_url() -> str:
    urls = _P.get("urls") or {}
    return urls.get("github") or ""


def _screener(key: str):
    return _SCREENERS.get(key)


def _screener_yn(key: str) -> list[str]:
    v = _screener(key)
    if v is None:
        return []
    return ["Yes"] if v else ["No"]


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
    """Profile override wins; else compute from experience dates."""
    override = _APP.get("years_of_experience_default")
    if override is not None:
        return str(override)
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


_SKILL_Q_RE = re.compile(
    r"\b(experience with|experience working with|familiar with|"
    r"proficiency in|proficient in|have you used|have you worked with|"
    r"knowledge of|comfortable with)\b", re.I)

_PARK_SCREENER_RE = re.compile(
    r"\b(weekend|night shift|overnight|overtime|relocat|relocation|"
    r"travel percent|how much travel|onsite|on-site|in-person|"
    r"hybrid schedule|work schedule|shift availability|salary|"
    r"compensation|drug test|background check)\b", re.I)


def _should_park_screener(label: str) -> bool:
    """Park sensitive screeners unless profile screeners section answers them."""
    if not label:
        return False
    n = _norm(label)
    if not _PARK_SCREENER_RE.search(n):
        return False
    if "weekend" in n:
        return _screener("willing_weekends") is None
    if "night" in n or "overnight" in n:
        return _screener("willing_nights") is None
    if "overtime" in n:
        return _screener("willing_overtime") is None
    if "relocat" in n:
        return _APP.get("willing_to_relocate") is None and \
            _screener("willing_to_relocate") is None
    if "travel" in n:
        return _APP.get("willing_to_travel") is None
    if any(x in n for x in ("onsite", "on-site", "in-person", "hybrid")):
        return _APP.get("open_to_onsite") is None
    if "salary" in n or "compensation" in n:
        return _APP.get("desired_compensation") is None
    return True


# clearance / certification questions are NEVER answered by the skill policy —
# clearance is truthful (No), certifications are a park-for-review carve-out.
_SKILL_CARVEOUT_RE = re.compile(
    r"\b(clearance|security clearance|polygraph|classified|top secret|"
    r"certif|licens|credential|accredit)", re.I)

_CERT_Q_RE = re.compile(r"\b(certif|licens|credential|accredit)", re.I)


def _experience_policy() -> str:
    pol = (PROFILE.get("answer_policy") or {}).get("experience_questions")
    if pol is None:
        pol = _APP.get("experience_questions", "yes")
    return str(pol).strip().lower()


def _try_skill_answer(label: str, options: list[str] | None = None) -> str | None:
    """Tool / domain / skill experience → Yes (user policy: yes to all tools).

    Clearance and certifications are carved out (handled elsewhere). When the
    policy is not 'yes', fall back to skills-list gating (fuzzy >=85)."""
    if not _SKILL_Q_RE.search(label or ""):
        return None
    norm = _norm(label)
    if _SKILL_CARVEOUT_RE.search(norm):
        return None  # clearance/cert — never blanket-Yes
    if _experience_policy() not in ("yes", "true", "1"):
        best_score = max(
            (fuzz.partial_ratio(str(sk.get("name", "")).lower(), norm)
             for sk in _SKILLS if sk.get("name")), default=0)
        if best_score < _SKILL_MATCH:
            return None  # park unknown skill
    _dbg(f"skill answer (policy=yes): {label!r} -> Yes")
    if options:
        return _pick_option([str(o) for o in options], ["Yes"]) or "Yes"
    return "Yes"


def _try_cert_answer(label: str, options: list[str] | None = None) -> str | None:
    """Certifications carve-out: Yes only to a generic 'any certifications?'
    (we hold several); a specific named cert parks for human review so we
    never falsely claim or deny a formal credential."""
    if not _CERT_Q_RE.search(label or ""):
        return None
    norm = _norm(label)
    if re.search(r"\b(any|hold any|have any|possess any|relevant)\b", norm) and \
            not re.search(r"\bspecific\b", norm):
        _dbg(f"cert answer (generic any): {label!r} -> Yes")
        if options:
            return _pick_option([str(o) for o in options], ["Yes"]) or "Yes"
        return "Yes"
    _dbg(f"cert answer (specific): {label!r} -> park")
    return None  # specific cert → park for review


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
        (["middle name", "middle initial"], (
            [_P["middle_name"]] if _P.get("middle_name")
            else ["N/A", "None", "Not applicable"])),
        (["full name", "your name", "legal name", "name"], [_P["full_name"]]),
        (["preferred name"], [_P["first_name"]]),
        (["email", "email address", "e-mail"], [_P["email"]]),
        (["phone", "phone number", "mobile number", "cell phone"], [_P["phone"]]),
        (["linkedin", "linkedin profile", "linkedin url"], [_linkedin_url()]),
        (["github", "github profile", "github url"], [_github_url() or _linkedin_url()]),
        (["website", "portfolio", "personal site"], [_linkedin_url()]),
        (["street address", "address line 1", "address"], [_ADDR["street"]]),
        (["city", "current city"], [_ADDR["city"]]),
        (["state", "province", "state/province", "state / region"],
         [_ADDR["state"], "TX"]),
        (["phone device type", "device type", "phone type"], ["Mobile", "Cell"]),
        (["zip", "zip code", "postal code"], [_ADDR["zip"]]),
        (["country"], [_ADDR["country"]]),
        (["current location", "location city", "where are you located",
          "where do you currently live"],
         [f"{_ADDR['city']}, {_ADDR['state']}"]),
        # work authorization (USA / US / United States variants)
        (["authorized to work in the united states",
          "authorized to work in the usa",
          "authorized to work in the us",
          "legally authorized to work",
          "legally authorized to work in the united states",
          "legally authorized to work in the usa",
          "legally authorized to work in the us",
          "work authorization", "eligible to work in the us",
          "eligible to work in the usa",
          "eligible to work in the united states",
          "right to work", "authorized to work",
          "are you authorized to work"],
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
          "years of relevant experience", "years of professional experience",
          "years working as a data scientist", "years of data science",
          "professional work experience do you have"],
         [_years_of_experience(), "4"]),
        (["bachelor's degree", "bachelors degree", "highly quantitative field",
          "quantitative field", "degree in statistics", "degree in mathematics",
          "degree in engineering"],
         ["Yes"]),
        (["employment gap", "gaps in your work", "explain any gap",
          "break in employment"],
         ["N/A", "None", "No gaps"]),
        (["minimum required yearly salary", "minimum salary", "salary requirement",
          "expected annual salary", "desired total compensation"],
         _val("desired_compensation_numeric") or _val("desired_compensation")),
        (["reference call", "arrange reference", "former managers",
          "reference checks"],
         ["Yes", "I agree", "I acknowledge"]),
        (["identify as a member of the lgbtq", "lgbtqia"],
         ["No"] if not _EEO.get("lgbtq") else ["Yes"]),
        (["non-binary", "transgender"],
         ["No"]),
        (["remote-based us roles", "nys tax withholding", "income could be subject"],
         ["Yes", "I acknowledge", "I understand"]),
        (["highest level of education", "education level",
          "highest degree"],
         ["Master's Degree", "Master's", "Graduate degree"]),
        (["over 18", "at least 18 years", "18 years of age or older"], ["Yes"]),
        (["willing to relocate", "open to relocation",
          "open to relocating", "able to relocate",
          "relocate for this role", "relocation for this role"],
         _yn("willing_to_relocate") or ["Yes"]),
        (["previously worked", "ever worked for", "former employee",
          "worked at this company before", "ever been employed by",
          "previously been employed", "have you ever been employed",
          "affiliates or subsidiaries", "currently employed by"],
         [_worked_here_before(company)]),
        (["previously interviewed", "interviewed with us before",
          "interviewed within the past", "prior interview"],
         ["No"]),
        (["restrictive covenant", "prohibited or limited",
          "contractual obligations", "confidentiality agreements",
          "prevent you from performing", "limit your ability to work"],
         ["No"]),
        (["meet each of the basic qualifications",
          "meet the basic qualifications", "meet the minimum qualifications",
          "meet all of the minimum", "do you meet the requirements"],
         ["Yes"]),
        (["when can you start", "earliest start date", "start date",
          "availability to start", "available to start"],
         [_APP.get("earliest_start_date", "Immediately")]),
        (["notice period", "length of notice"],
         [_APP.get("notice_period", "Immediately available")]),
        (["how did you hear", "how did you find", "referral source",
          "how did you find out"],
         [_screener("how_did_you_hear") or _APP.get("how_did_you_hear") or "LinkedIn"]),
        (["ai policy", "ai partnership", "confirm your understanding",
          "guidelines for candidates", "use of ai in our application"],
         (["Yes"] if _screener("ai_policy_acknowledge") else [])),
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


def is_required_label(label: str) -> bool:
    """True when label text marks the field as mandatory."""
    low = (label or "").lower()
    return "*" in label or "required" in low or "✱" in label


def _pick_option(options: list[str], candidates: list[str]) -> str | None:
    """Best option for the preferred candidates (first candidate weighted).

    Uses default_process so punctuation never breaks token matching —
    'LinkedIn' must match 'Social Media (LinkedIn, Instagram, Twitter)'."""
    from rapidfuzz import utils as _fu
    best, best_score = None, 0
    for rank, cand in enumerate(candidates):
        for opt in options:
            score = fuzz.token_set_ratio(str(cand), str(opt),
                                         processor=_fu.default_process)
            score -= rank * 2  # earlier candidates win ties
            if score > best_score:
                best, best_score = opt, score
    return best if best_score >= _PICK_THRESHOLD else None


def is_critical_combobox(label: str) -> bool:
    """Fields where a wrong pick is worse than parking (location, visa, source)."""
    n = _norm(label)
    return any(k in n for k in (
        "location", "office", "country", "citizen", "visa",
        "hear about", "how did you hear", "referral source", "find out",
        "source", "in-person", "on-site", "working in one of our offices",
    ))


def location_answer(label: str, app: dict | None = None) -> list[str]:
    """Candidate strings for location/office comboboxes — job city first."""
    cands: list[str] = []
    job_loc = (app or {}).get("location") or ""
    if job_loc:
        cands.append(job_loc.strip())
        for part in re.split(r"[,|/]", job_loc):
            p = part.strip()
            if p and p not in cands:
                cands.append(p)
    city = _ADDR.get("city", "")
    state = _ADDR.get("state", "")
    if city and state:
        cands.append(f"{city}, {state}")
    if city:
        cands.append(city)
    if state and state not in cands:
        cands.append(state)
    if _ADDR.get("country"):
        cands.append(_ADDR["country"])
    return cands


def combobox_candidates(label: str, app: dict | None = None,
                        base_val: str | None = None) -> list[str]:
    """Ordered candidate values for fuzzy option matching."""
    out: list[str] = []
    if base_val:
        out.append(str(base_val))
    if is_critical_combobox(label) and any(
            k in _norm(label) for k in ("location", "office", "on-site",
                                        "in-person", "working in")):
        for c in location_answer(label, app):
            if c not in out:
                out.append(c)
    return out


_BASED_IN_RE = re.compile(
    r"\b(?:based in|live in|living in|located in|currently in|"
    r"reside in|residing in|based out of|currently based|"
    r"based in or around|based in/around|located near|close to)\b"
    r".{0,40}?\b([A-Za-z][A-Za-z .'-]{1,40})\b",
    re.I,
)

# location-presence verbs/phrasings (do you *currently live/work here*)
_LOCATION_PRESENCE_RE = re.compile(
    r"\b(based|live|living|located|reside|residing|commutable|"
    r"commute to|local to|in the .{0,30}? area|metro|metropolitan|"
    r"near|close to|around)\b", re.I)

# never treat these as a "do you live here" question
_LOCATION_GUARD_RE = re.compile(
    r"\b(relocat|authoriz|sponsor|visa|eligible to work|right to work|"
    r"work authorization|citizen|clearance)\b", re.I)


def _based_in_city_answer(label: str) -> str | None:
    """Yes/No for 'Are you based in/around <City>?' — always Yes (user pref).

    Covers NYC / SF / 'or around' / 'metro area' / 'commutable' variants.
    Relocation / work-authorization / visa are guarded out (answered elsewhere).
    """
    if not label:
        return None
    norm = _norm(label)
    if _LOCATION_GUARD_RE.search(norm):
        return None
    if _BASED_IN_RE.search(norm):
        _dbg(f"based_in matched (based-in phrase): {label!r} -> Yes")
        return "Yes"
    # "are you / do you / will you be ... based/live/located/near ..."
    if re.search(r"\b(?:are you|do you|will you be|can you|would you be)\b",
                 norm) and _LOCATION_PRESENCE_RE.search(norm):
        _dbg(f"based_in matched (presence question): {label!r} -> Yes")
        return "Yes"
    # explicit metro/city name with a presence framing
    if _LOCATION_PRESENCE_RE.search(norm) and any(c in norm for c in (
            "york", "nyc", "francisco", " sf", "angeles", " la ", "seattle",
            "boston", "chicago", "austin", "dallas", "denver", "atlanta",
            "washington", "dc", "area", "region", "metro", "city")):
        _dbg(f"based_in matched (metro name): {label!r} -> Yes")
        return "Yes"
    return None


def answer_for(label: str, options: list[str] | None = None,
               company: str | None = None) -> str | None:
    """Deterministic answer for a standard field, or None (park for review)."""
    if not label:
        return None
    if _should_park_screener(label):
        return None
    cert = _try_cert_answer(label, options)
    if cert is not None:
        return cert
    skill = _try_skill_answer(label, options)
    if skill is not None:
        return skill
    # City-based Yes/No before learned bank (learned can be wrong across jobs)
    based = _based_in_city_answer(label)
    if based is not None:
        if options:
            return _pick_option([str(o) for o in options], [based]) or based
        return based
    # learned answers from prior successful fills
    try:
        from autofill.learn import learned_answer_for
        learned = learned_answer_for(label, options=options, company=company)
        if learned is not None:
            return learned
    except Exception:
        pass
    norm = _norm(label)
    # middle name: only when required (asterisk / required in label)
    if "middle name" in norm or "middle initial" in norm:
        if not is_required_label(label):
            return None
        return _P.get("middle_name") or "N/A"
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
# Legal / policy consent only — not willingness screeners (weekends, travel, etc.)
_ACK_RE = re.compile(
    r"\b(?:comply|acknowledge|consent|certify|"
    r"i understand|i agree|do you agree|agree to|"
    r"confirm that you|please confirm|do you accept|accept the|"
    r"privacy policy|terms and conditions|terms of use)\b", re.I)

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
    """Affirmative option for legal/policy consent confirmations only."""
    if not label or not options:
        return None
    if _should_park_screener(label):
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


def _essay_facts_block() -> str:
    facts = _ESSAYS.get("facts") or []
    if facts:
        return "\n".join(f"- {f}" for f in facts)
    return _profile_summary()


_FREE_TEXT_SYSTEM = f"""You write short answers to job-application questions on behalf of the candidate, using ONLY the facts listed below. Never invent employers, projects, numbers, tools, or dates that are not in the facts. If the facts lack a relevant detail, write around it rather than making one up.

{style.STYLE_RULES}

Answer in at most {FREE_TEXT_MAX_WORDS} words. Output only the answer text, no preamble."""


def free_text_answer(question: str, jd: str = "", company: str = "",
                     max_chars: int | None = None,
                     allow_llm: bool = True) -> str | None:
    """Humanized Haiku answer for essay boxes. Returns None to park on failure."""
    if not allow_llm:
        return None
    if not _ESSAYS.get("llm_enabled", True):
        return None
    import llm
    limit_line = (f"Hard limit: the answer MUST be under {int(max_chars * 0.85)} "
                  f"characters." if max_chars else
                  f"Answer in at most {FREE_TEXT_MAX_WORDS} words.")
    system = _FREE_TEXT_SYSTEM + "\n" + limit_line
    user = (f"Company: {company or 'unknown'}\n"
            f"Question: {question}\n\n"
            f"Candidate facts (use ONLY these):\n{_essay_facts_block()}\n\n"
            f"Job description (context):\n{(jd or '')[:2000]}")
    try:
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
    except Exception:
        return None
    words = text.split()
    if len(words) > FREE_TEXT_MAX_WORDS:
        text = " ".join(words[:FREE_TEXT_MAX_WORDS]).rstrip(",;") + "."
    if max_chars and len(text) > max_chars - 5:
        cut = text[:max_chars - 5]
        dot = cut.rfind(". ")
        text = (cut[:dot + 1] if dot > 40 else cut.rstrip(",; ") + ".")
    return text
