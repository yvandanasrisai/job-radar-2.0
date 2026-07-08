"""
batch_email_only.py — Email-only outreach for 6 new companies.
Creates Gmail drafts ONLY for contacts with emails. No li_pending entries added to tracker.
Contacts discovered via Apollo search; emails inferred from company domain pattern.

Run: python batch_email_only.py
"""
import json, subprocess, sys, os

sys.path.insert(0, r"C:\JobRadar")
OUTREACH_PY = r"C:\JobRadar\outreach\outreach.py"
PEOPLE_JSON = r"C:\JobRadar\outreach\people.json"
PYTHON      = sys.executable


def em(name: str, domain: str) -> str:
    """firstname.lastname@domain  (uses first word + last word of name)."""
    parts = name.lower().split()
    if len(parts) >= 2:
        return f"{parts[0]}.{parts[-1]}@{domain}"
    return f"{parts[0]}@{domain}"


def p(name, title, domain, li="", utd=False, source="apollo"):
    first = name.split()[0]
    return {
        "full_name": name, "first_name": first, "title": title,
        "email": em(name, domain),
        "linkedin_url": f"https://www.linkedin.com/in/{li}" if li else "",
        "is_utd_alum": utd, "office_city": "", "source": source
    }


COMPANIES = [

    {
        "company": "StubHub",
        "role": "Software Engineer I - Open Distribution",
        "applied": True,
        "people": [
            p("Brian Fersini",   "Senior Technical Talent Acquisition Partner", "stubhub.com", "brian-fersini-636697106"),
            p("Jahlazha Johnson","Talent Acquisition Specialist",               "stubhub.com", "jahlazha-johnson678"),
            p("Timothy Sweetser","Machine Learning Engineer",                   "stubhub.com", "timothysweetser"),
            p("Olivia Nuzum",    "Data Scientist",                              "stubhub.com", "olivia-nuzum"),
            p("Cole Romano",     "Analytics Engineer",                          "stubhub.com", "cole-romano"),
            p("Shruti Narula",   "Analytics Engineer",                          "stubhub.com", "shrutinarula14"),
        ],
    },

    {
        "company": "LogicMonitor",
        "role": "AI/ML Engineer",
        "applied": True,
        "people": [
            p("Dean Wolfe",          "Talent Acquisition Manager",             "logicmonitor.com", "deanwolfe"),
            p("Tom Diegel",          "Senior Talent Acquisition Specialist",   "logicmonitor.com", "tom-diegel-3b216773"),
            p("Derrick White",       "Talent Acquisition Associate",           "logicmonitor.com", "derrickwhite512"),
            p("Alan Deng",           "Lead AI/ML Engineer",                    "logicmonitor.com", "alan-deng"),
            p("Jeremy Tavener",      "Director of Engineering",                "logicmonitor.com", "jeremytavener"),
            p("Tarandeep Labana",    "Engineering Manager",                    "logicmonitor.com", "tarandeeplabana"),
        ],
    },

    {
        "company": "Edwards Lifesciences",
        "role": "Data Engineer",
        "applied": True,
        "people": [
            p("Gerry Erwine",    "Senior Recruiter, Talent Acquisition",   "edwards.com", "gerry-erwine-872143b"),
            p("Dan Garriott",    "Talent Acquisition Manager",             "edwards.com", "dangarriott"),
            p("Preston Massey",  "Talent Acquisition Manager",             "edwards.com", "preston-massey-61934817b"),
            p("Sarah Titmas",    "Talent Acquisition Specialist",          "edwards.com", "sarah-titmas"),
            p("Madison Binsfeld","Senior AI/ML Engineer",                  "edwards.com", "madison-binsfeld"),
            p("Deniz Oztas",     "Engineer II, Data Scientist",            "edwards.com", "denizyo"),
        ],
    },

    {
        "company": "Federal Express Corporation",
        "role": "AI Engineer II",
        "applied": True,
        "people": [
            p("Ekelius Myers",       "Talent Acquisition Specialist",      "fedex.com", "ekelius-myers-36810720"),
            p("Kelly Jenkins",       "Talent Acquisition Specialist",      "fedex.com", "kellyjenkinsreadytowork"),
            p("Yolanda Richardson",  "Talent Acquisition Specialist",      "fedex.com", "yolanda-richardson-90006548"),
            p("Jayne Jensen",        "Talent Acquisition Specialist",      "fedex.com", "jayne-jensen-532b6a27"),
            p("Varshitha Gudimalla", "AI/ML Engineer",                     "fedex.com", "varsh-g-aiml-engineer"),
            p("Sathwik Reddy",       "AI/ML Engineer",                     "fedex.com", "sathwik-reddy425"),
        ],
    },

    {
        "company": "Huron",
        "role": "Data Platform Engineer",
        "applied": True,
        "people": [
            p("Jessica Yudin",     "Recruiting Manager, Talent Acquisition",  "huronconsultinggroup.com", "jessicayudin"),
            p("Jennifer Graziano", "Recruiting Manager, Talent Acquisition",  "huronconsultinggroup.com", "jennifer-houde-graziano-87163428"),
            p("Deana Taylor",      "Senior Recruiter, Talent Acquisition",    "huronconsultinggroup.com", "deana-taylor-540aa77"),
            p("Maggie Forestieri", "Director, Talent Acquisition",            "huronconsultinggroup.com", "maggie-reilly-forestieri-54864a11"),
            p("Martha Tedesco",    "Talent Acquisition Manager",              "huronconsultinggroup.com", "martha-tedesco-mt"),
            p("Nicholas Pierson",  "Data Scientist",                          "huronconsultinggroup.com", "nmpierson"),
        ],
    },

    {
        "company": "Ro",
        "role": "AI Engineer",
        "applied": True,
        "people": [
            p("Jay Powlle",      "Senior Gen AI Engineer",    "ro.co", "jaypowlle"),
            p("Taylor Smith",    "Staff Software Engineer",   "ro.co", "taylor-smith-53b40269"),
            p("Pushpesh Gupta",  "Staff Software Engineer",   "ro.co", "pushpesh-gupta-2323781b"),
            p("Dheeraj Sayala",  "Staff Software Engineer",   "ro.co", "dheerosaur"),
            p("Muksit Jamil",    "Staff Software Engineer",   "ro.co", "muksit-jamil"),
            p("Kevin Anderson",  "Staff Software Engineer",   "ro.co", "anderskev"),
        ],
    },

]


def run_company(entry: dict) -> None:
    company = entry["company"]
    role    = entry["role"]
    applied = entry.get("applied", True)
    people  = entry["people"]

    # Email-only: filter to contacts WITH emails (no LinkedIn-only entries → no li_pending)
    email_people = [p for p in people if p.get("email")]
    if not email_people:
        print(f"  [SKIP] {company} — no email contacts found")
        return

    print(f"\n{'='*62}")
    print(f"  {company}  -  {role}")
    print(f"  {len(email_people)} email contact(s)")
    print(f"{'='*62}")

    with open(PEOPLE_JSON, "w", encoding="utf-8") as f:
        json.dump(email_people, f, indent=2, ensure_ascii=False)

    cmd = [PYTHON, OUTREACH_PY, company, role,
           "--people", PEOPLE_JSON, "--drafts"]
    if not applied:
        cmd.append("--networking")

    result = subprocess.run(cmd, capture_output=True, text=True,
                            cwd=r"C:\JobRadar", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    print(result.stdout)
    if result.stderr.strip():
        # Only print non-encoding errors
        errs = [l for l in result.stderr.strip().splitlines()
                if "UnicodeEncodeError" not in l and "charmap" not in l and "cp1252" not in l]
        if errs:
            print("  STDERR:", "\n  ".join(errs))


if __name__ == "__main__":
    print(f"Email-only outreach for {len(COMPANIES)} companies\n")
    for entry in COMPANIES:
        run_company(entry)

    print("\n" + "="*62)
    print("DONE - Check vandanasrisaiyedla@gmail.com -> Drafts")
    print("="*62)
    print()
    print("Email patterns used (extrapolated from domain):")
    print("  StubHub             -> firstname.lastname@stubhub.com")
    print("  LogicMonitor        -> firstname.lastname@logicmonitor.com")
    print("  Edwards Lifesciences -> firstname.lastname@edwards.com")
    print("  FedEx               -> firstname.lastname@fedex.com")
    print("  Huron               -> firstname.lastname@huronconsultinggroup.com")
    print("  Ro                  -> firstname.lastname@ro.co")
    print()
    print("NOTE: These are pattern-inferred emails (same method Apollo uses")
    print("      for 'extrapolated' emails). Verify via Apollo if bounces occur.")
