"""
batch_drafts.py — Create Gmail drafts + LinkedIn tracker rows for all 17-company run.
Writes people.json per company, then calls outreach.py --drafts.
Run: python batch_drafts.py
"""
import json, subprocess, sys, os

sys.path.insert(0, r"C:\JobRadar")
OUTREACH_PY  = r"C:\JobRadar\outreach\outreach.py"
PEOPLE_JSON  = r"C:\JobRadar\outreach\people.json"
PYTHON       = sys.executable

# ---------------------------------------------------------------------------
# Company data — built from LinkedIn + Apollo research session
# Contacts without a confirmed email get LinkedIn connection notes (li_pending).
# Contacts with email get Gmail drafts created automatically.
#
# is_utd_alum=True  → alum referral template
# Recruiter titles  → auto-detected by classify.is_recruiter()
# ---------------------------------------------------------------------------
COMPANIES = [

    # ── PRIORITY 1 ──────────────────────────────────────────────────────────

    {
        "company": "AEG",
        "role": "Associate Data Scientist",
        "applied": True,
        "people": [
            {"full_name": "Todd Nakasone",    "first_name": "Todd",    "title": "Director, Talent Acquisition",       "email": "", "linkedin_url": "https://www.linkedin.com/in/toddnakasone",    "is_utd_alum": False, "office_city": "Los Angeles, CA", "source": "linkedin"},
            {"full_name": "Arman Aynaszyan",  "first_name": "Arman",   "title": "Senior Data Scientist",               "email": "", "linkedin_url": "https://www.linkedin.com/in/armanayn",          "is_utd_alum": False, "office_city": "",               "source": "linkedin"},
            {"full_name": "Ben Tompson",       "first_name": "Ben",     "title": "Senior Business Intelligence Engineer","email": "", "linkedin_url": "https://www.linkedin.com/in/ben-tompson",       "is_utd_alum": False, "office_city": "",               "source": "linkedin"},
        ],
    },

    {
        "company": "Latham & Watkins",
        "role": "Data Scientist",
        "applied": True,
        "people": [
            {"full_name": "Aaron McBurnie",   "first_name": "Aaron",   "title": "Business Services Recruiting Sr. Specialist", "email": "aaron.mcburnie@lw.com",       "linkedin_url": "https://www.linkedin.com/in/aaron-mcburnie-427a41b4",  "is_utd_alum": False, "office_city": "",           "source": "apollo"},
            {"full_name": "Jordyn Nyer",       "first_name": "Jordyn",  "title": "Senior Business Services Recruiting Specialist", "email": "",                          "linkedin_url": "https://www.linkedin.com/in/jordyn-nyer-b946a7119",   "is_utd_alum": False, "office_city": "",           "source": "linkedin"},
            {"full_name": "Charlotte Peak",    "first_name": "Charlotte","title": "Senior Manager of Data Science",       "email": "",                          "linkedin_url": "https://www.linkedin.com/in/charlottepeak",            "is_utd_alum": False, "office_city": "Boston, MA", "source": "linkedin"},
            {"full_name": "Tessa Bondurant",   "first_name": "Tessa",   "title": "Senior Director, Technology & Business Intelligence", "email": "",               "linkedin_url": "https://www.linkedin.com/in/tessa-bondurant-761aa411", "is_utd_alum": False, "office_city": "Los Angeles, CA", "source": "linkedin"},
            {"full_name": "Michael Schnapp",   "first_name": "Michael", "title": "People Analytics & HR Operations",     "email": "",                          "linkedin_url": "https://www.linkedin.com/in/michaelschnapp",           "is_utd_alum": False, "office_city": "",           "source": "linkedin"},
        ],
    },

    {
        "company": "Brown & Brown",
        "role": "Data Engineer",
        "applied": True,
        "people": [
            {"full_name": "Kristal Giorgio",   "first_name": "Kristal", "title": "Talent Acquisition Team Leader",      "email": "", "linkedin_url": "https://www.linkedin.com/in/kristalgiorgio",               "is_utd_alum": False, "office_city": "Daytona Beach, FL", "source": "linkedin"},
            {"full_name": "Jade Edwards",       "first_name": "Jade",    "title": "Senior Talent Acquisition Partner",   "email": "", "linkedin_url": "https://www.linkedin.com/in/jade-edwards-",               "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Himaja Rao",         "first_name": "Himaja",  "title": "Cloud Data Engineer",                 "email": "", "linkedin_url": "https://www.linkedin.com/in/himajaboinapally",            "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Krishnapriya Ravi",  "first_name": "Krishnapriya", "title": "Director, Data Analytics & Visualization", "email": "", "linkedin_url": "https://www.linkedin.com/in/krishnapriyaravi",   "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Matthew Morales",    "first_name": "Matthew", "title": "Head of Data Engineering",            "email": "", "linkedin_url": "https://www.linkedin.com/in/matthew-morales-34754656",   "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
        ],
    },

    {
        "company": "Florida Power & Light",
        "role": "Associate Data Scientist",
        "applied": True,
        "people": [
            {"full_name": "Robert Burgess",    "first_name": "Robert",   "title": "Customer Services & Power Generation Recruiter", "email": "", "linkedin_url": "https://www.linkedin.com/in/robert-burgess-9564308", "is_utd_alum": False, "office_city": "Juno Beach, FL",   "source": "linkedin"},
            {"full_name": "Maria Presa Reyes", "first_name": "Maria",    "title": "Senior Data Scientist",                         "email": "", "linkedin_url": "https://www.linkedin.com/in/maria-presa-reyes",     "is_utd_alum": False, "office_city": "Miami, FL",        "source": "linkedin"},
            {"full_name": "Chris White",        "first_name": "Chris",    "title": "Senior Manager, Data Sciences",                 "email": "", "linkedin_url": "https://www.linkedin.com/in/chris-white-9286b24a",  "is_utd_alum": False, "office_city": "Miami, FL",        "source": "linkedin"},
            {"full_name": "Alexandre Aleximenes","first_name": "Alexandre","title": "Director, Artificial Intelligence & Innovation","email": "", "linkedin_url": "https://www.linkedin.com/in/aleximenes",           "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
        ],
    },

    # ── PRIORITY 2 ──────────────────────────────────────────────────────────

    {
        "company": "OpenAI",
        "role": "Research Engineer",
        "applied": True,
        "people": [
            {"full_name": "Joe McCormick",     "first_name": "Joe",      "title": "Engineering Recruiting",              "email": "", "linkedin_url": "https://www.linkedin.com/in/josephmccormick1",          "is_utd_alum": False, "office_city": "San Francisco, CA", "source": "linkedin"},
            {"full_name": "Reza Tabrizi",       "first_name": "Reza",     "title": "Engineer at OpenAI",                  "email": "", "linkedin_url": "https://www.linkedin.com/in/raytabrizi",                "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Nicolas Huang",      "first_name": "Nicolas",  "title": "Member of Technical Staff at OpenAI", "email": "", "linkedin_url": "https://www.linkedin.com/in/nsiyu",                     "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Rohan Shah",         "first_name": "Rohan",    "title": "Member of Technical Staff at OpenAI", "email": "", "linkedin_url": "https://www.linkedin.com/in/rohan-shah13",              "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
            {"full_name": "Ananya Aggarwal",    "first_name": "Ananya",   "title": "Member of Technical Staff at OpenAI", "email": "", "linkedin_url": "https://www.linkedin.com/in/ananya-aggarwal-2002121a9", "is_utd_alum": False, "office_city": "",                 "source": "linkedin"},
        ],
    },

    {
        "company": "GitHub",
        "role": "Machine Learning Engineer",
        "applied": True,
        "people": [
            {"full_name": "Franco Bulaon",       "first_name": "Franco",      "title": "University Recruitment at GitHub",                "email": "", "linkedin_url": "https://www.linkedin.com/in/franco-bulaon-86a77151",          "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Subhalakshmi H.",      "first_name": "Subhalakshmi","title": "Technical Recruiter, Software Engineering",       "email": "", "linkedin_url": "https://www.linkedin.com/in/subhalaksh",                      "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Piyush Chandra",       "first_name": "Piyush",      "title": "Revenue Intelligence and Data Strategy at GitHub", "email": "", "linkedin_url": "https://www.linkedin.com/in/piyushchandra",                   "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Akshit Thavanati",     "first_name": "Akshit",      "title": "Software Engineer at GitHub",                     "email": "", "linkedin_url": "https://www.linkedin.com/in/akshit-thavanati",                "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Michelle Lou",          "first_name": "Michelle",    "title": "Customer Success Analytics at GitHub",            "email": "", "linkedin_url": "https://www.linkedin.com/in/michelle-lou1",                   "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        "company": "AIG",
        "role": "Business Data Analyst",
        "applied": True,
        "people": [
            {"full_name": "Saif Sarwar",          "first_name": "Saif",     "title": "Chief Data Office at AIG",                         "email": "", "linkedin_url": "https://www.linkedin.com/in/saif-sarwar1",                                 "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Rachna Patel",          "first_name": "Rachna",   "title": "Data Engineer | ETL | Python | AWS | Snowflake",   "email": "", "linkedin_url": "https://www.linkedin.com/in/rac1904",                                      "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Krishna Sai Neelisetti","first_name": "Krishna",  "title": "Gen AI Product Analyst | P&C Insurance",           "email": "", "linkedin_url": "https://www.linkedin.com/in/krishna-sai-neelisetti857bb71b7",            "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Neha Thombare",         "first_name": "Neha",     "title": "Business Analyst | Power BI | Insurance Analytics", "email": "", "linkedin_url": "https://www.linkedin.com/in/neha-hemantkumar-thombare-496627252",         "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Shiva Datha Aitha",     "first_name": "Shiva",    "title": "Financial Analyst | SQL | Python | PowerBI",        "email": "", "linkedin_url": "https://www.linkedin.com/in/shiva-datha-aitha",                          "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        "company": "Roblox",
        "role": "Software Engineer, Data Engineering",
        "applied": True,
        "people": [
            {"full_name": "Dhairya Shah",    "first_name": "Dhairya",  "title": "Analytics and Data Engineering at Roblox",  "email": "", "linkedin_url": "https://www.linkedin.com/in/dhairya11",      "is_utd_alum": False, "office_city": "San Mateo, CA", "source": "linkedin"},
            {"full_name": "Udisha Madnani",  "first_name": "Udisha",   "title": "People Data Scientist at Roblox",           "email": "", "linkedin_url": "https://www.linkedin.com/in/udisha-madnani",  "is_utd_alum": False, "office_city": "",             "source": "linkedin"},
            {"full_name": "Jaeyong Sung",    "first_name": "Jaeyong",  "title": "Principal Machine Learning at Roblox",      "email": "", "linkedin_url": "https://www.linkedin.com/in/jaeyongsung",    "is_utd_alum": False, "office_city": "",             "source": "linkedin"},
            {"full_name": "Samyukt Metta",   "first_name": "Samyukt",  "title": "Software Engineer at Roblox",               "email": "", "linkedin_url": "https://www.linkedin.com/in/samyukt",         "is_utd_alum": False, "office_city": "",             "source": "linkedin"},
            {"full_name": "Daniel Angel",    "first_name": "Daniel",   "title": "Software Engineer at Roblox",               "email": "", "linkedin_url": "https://www.linkedin.com/in/danielkangel",   "is_utd_alum": False, "office_city": "",             "source": "linkedin"},
        ],
    },

    {
        "company": "CarMax",
        "role": "Data Engineer",
        "applied": True,
        "people": [
            # Misty Snead — primary target per user instruction; email inferred from CarMax pattern
            {"full_name": "Misty Snead",    "first_name": "Misty",   "title": "Senior Technology Recruiter",             "email": "misty.snead@carmax.com",  "linkedin_url": "",                                                        "is_utd_alum": False, "office_city": "Richmond, VA", "source": "apollo"},
            {"full_name": "Daniela Reyes",  "first_name": "Daniela", "title": "Recruiter at CarMax",                    "email": "",                        "linkedin_url": "https://www.linkedin.com/in/daniela-reyes1",              "is_utd_alum": False, "office_city": "",            "source": "linkedin"},
            {"full_name": "Karthik Giri",   "first_name": "Karthik", "title": "Senior AI/ML Engineer at CarMax",        "email": "",                        "linkedin_url": "https://www.linkedin.com/in/karthik-giri-6b2344184",     "is_utd_alum": False, "office_city": "",            "source": "linkedin"},
            {"full_name": "Rahul Patil",    "first_name": "Rahul",   "title": "Principal Software Engineer at CarMax",  "email": "",                        "linkedin_url": "https://www.linkedin.com/in/rahulpatil017",               "is_utd_alum": False, "office_city": "",            "source": "linkedin"},
            {"full_name": "Omer Ali",       "first_name": "Omer",    "title": "Software Engineer at CarMax",            "email": "",                        "linkedin_url": "https://www.linkedin.com/in/omer-ali-363a72251",          "is_utd_alum": False, "office_city": "",            "source": "linkedin"},
        ],
    },

    {
        "company": "Microsoft",
        "role": "Software Engineer II",
        "applied": True,
        "people": [
            # Sumer Pariani — UTD alum (MS ITM @ UT Dallas)
            {"full_name": "Sumer Pariani",       "first_name": "Sumer",      "title": "Data Analyst at Microsoft",       "email": "", "linkedin_url": "https://www.linkedin.com/in/sumerpariani",                            "is_utd_alum": True,  "office_city": "", "source": "linkedin"},
            {"full_name": "Manikanta Kosiganti",  "first_name": "Manikanta",  "title": "Data Scientist at Microsoft",     "email": "", "linkedin_url": "https://www.linkedin.com/in/manikanta-raghava-bharadwaj-kosiganti", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Ranjith Kommidi",      "first_name": "Ranjith",    "title": "Software Engineer II at Microsoft","email": "", "linkedin_url": "https://www.linkedin.com/in/ranjith-kommidi",                        "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Tushar Kumar",          "first_name": "Tushar",     "title": "Software Engineer II at Microsoft","email": "", "linkedin_url": "https://www.linkedin.com/in/2805tusharkumar",                        "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Meghna Mathur",         "first_name": "Meghna",     "title": "Senior Software Engineer at Microsoft","email": "", "linkedin_url": "https://www.linkedin.com/in/meghna-mathur-aa55b4121",            "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        "company": "Omnicell",
        "role": "Data Engineer",
        "applied": True,
        "people": [
            {"full_name": "Sanjay Kumar Dubey",       "first_name": "Sanjay",      "title": "Data and AI/ML Manager",                                 "email": "", "linkedin_url": "https://www.linkedin.com/in/sanjaydubey01",                         "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Apurva Kasala",             "first_name": "Apurva",      "title": "Lead Data Engineer | Databricks | Cloud",               "email": "", "linkedin_url": "https://www.linkedin.com/in/apurva-reddy",                          "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Naga Koteswara Rao Polisetty","first_name": "Naga",      "title": "Software Engineer | Certified Data & AI Engineer",      "email": "", "linkedin_url": "https://www.linkedin.com/in/naga-koteswara-rao-polisetty-43337a80", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Christopher Axum",          "first_name": "Christopher", "title": "Software Engineering Manager",                           "email": "", "linkedin_url": "https://www.linkedin.com/in/christopher-axum-8783bb8",              "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Kushagra Gupta",            "first_name": "Kushagra",    "title": "Software Engineer II at Omnicell",                       "email": "", "linkedin_url": "https://www.linkedin.com/in/kushagragupta95",                       "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        "company": "Amazon",
        "role": "Data Engineer, WW Pricing",
        "applied": True,
        "people": [
            # Muzaffar Shaik — UTD alum (MSBA @ UTD) — may already be in tracker for Amazon Robotics
            {"full_name": "Bharath Kumar Natarajan", "first_name": "Bharath",  "title": "Business Intelligence Engineer at Amazon", "email": "", "linkedin_url": "https://www.linkedin.com/in/bharathkumarnatarajan", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Muzaffar Shaik",           "first_name": "Muzaffar", "title": "Business Analyst at Amazon | MSBA @ UTD",  "email": "", "linkedin_url": "https://www.linkedin.com/in/muzaffarshaik",       "is_utd_alum": True,  "office_city": "", "source": "linkedin"},
            {"full_name": "Lipi Patel",               "first_name": "Lipi",     "title": "Technical Operations Manager, Big Data at AWS", "email": "", "linkedin_url": "https://www.linkedin.com/in/patellipi",       "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Hrishika Reddy Vadde",     "first_name": "Hrishika", "title": "Analyst at Amazon | Product & Technology",  "email": "", "linkedin_url": "https://www.linkedin.com/in/hrishikareddyvadde", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Jaswanth Mopathi",         "first_name": "Jaswanth", "title": "SDE 2 at AWS",                              "email": "", "linkedin_url": "https://www.linkedin.com/in/jaswanthmopathi",    "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        # ICF: 1 contact only. IMPORTANT: add relocation note when sending.
        # "I'm fully prepared to relocate to New Mexico immediately at my own
        #  expense if selected — this opportunity is exactly the kind of work I want to do."
        "company": "ICF",
        "role": "Rural Health Program Data Analyst",
        "applied": True,
        "people": [
            {"full_name": "Joshua Criddle", "first_name": "Joshua", "title": "Lead Technical Sourcer & Recruiter", "email": "joshua.criddle@icf.com", "linkedin_url": "https://www.linkedin.com/in/joshua-criddle-03631264", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    {
        "company": "Labcorp",
        "role": "Associate Data Scientist",
        "applied": True,
        "people": [
            {"full_name": "Rohan Sheelvant",  "first_name": "Rohan",   "title": "Data Scientist at Labcorp",         "email": "", "linkedin_url": "https://www.linkedin.com/in/rohan-sheelvant",   "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Chandana P.",       "first_name": "Chandana","title": "Data Scientist at Labcorp",         "email": "", "linkedin_url": "https://www.linkedin.com/in/chandanapoloju",   "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Pritesh Ambavane",  "first_name": "Pritesh", "title": "Data Analyst 1 at Labcorp",         "email": "", "linkedin_url": "https://www.linkedin.com/in/priteshambavane",  "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Sai Krishna Kota",  "first_name": "Sai",     "title": "Data Engineer & Analytics at Labcorp", "email": "", "linkedin_url": "https://www.linkedin.com/in/saikrishna-kota", "is_utd_alum": False, "office_city": "", "source": "linkedin"},
            {"full_name": "Eunshil Shin",      "first_name": "Eunshil", "title": "Senior Data Analyst at Labcorp",    "email": "", "linkedin_url": "https://www.linkedin.com/in/eunshil",           "is_utd_alum": False, "office_city": "", "source": "linkedin"},
        ],
    },

    # ── SKIPPED (no contacts found yet) ─────────────────────────────────────
    # Snap Inc.              — LinkedIn page not found (tried multiple slugs)
    # Cook Children's        — LinkedIn page not found
    # Courier Health         — LinkedIn page no longer exists
]


def run_company(entry: dict) -> None:
    company  = entry["company"]
    role     = entry["role"]
    applied  = entry.get("applied", True)
    people   = entry["people"]

    print(f"\n{'='*62}")
    print(f"  {company}  —  {role}")
    print(f"{'='*62}")

    with open(PEOPLE_JSON, "w", encoding="utf-8") as f:
        json.dump(people, f, indent=2, ensure_ascii=False)

    cmd = [PYTHON, OUTREACH_PY, company, role,
           "--people", PEOPLE_JSON, "--drafts"]
    if not applied:
        cmd.append("--networking")

    result = subprocess.run(cmd, capture_output=True, text=True, cwd=r"C:\JobRadar")
    print(result.stdout)
    if result.stderr.strip():
        print("  STDERR:", result.stderr.strip())


if __name__ == "__main__":
    print(f"Processing {len(COMPANIES)} companies...\n")
    for entry in COMPANIES:
        run_company(entry)

    print("\n" + "="*62)
    print("DONE — Check vandanasrisaiyedla@gmail.com → Drafts")
    print("       and outreach_review.xlsx → Pending sheet for LinkedIn messages")
    print("="*62)
    print("\n⚠  ICF NOTE: Before sending Joshua Criddle's email, add:")
    print('   "I\'m fully prepared to relocate to New Mexico immediately')
    print('    at my own expense if selected."')
    print("\n⚠  FPL NOTE: Verify Chris White is still at FPL before sending")
    print("   (Apollo showed The Spear Group as possible current employer).")
    print("\n⚠  MISSING: Snap Inc, Cook Children's, Courier Health — contacts still needed.")
