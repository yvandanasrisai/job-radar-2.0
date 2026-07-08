"""Humanized-writing contract for all LLM-generated application text.

Every essay answer, "why us" box, and cover-letter paragraph must read like a
person wrote it. STYLE_RULES is injected into the system prompt; lint() checks
the output; scrub() is the mechanical fallback after one retry.
"""
import re

# Single words banned as standalone words (word-boundary match).
_BANNED_WORDS = [
    "certainly", "absolutely", "essentially", "very", "really",
]

# Multi-word phrases banned anywhere (case-insensitive).
_BANNED_PHRASES = [
    "in order to", "due to the fact that", "it is important to note that",
    "that being said", "as an ai language model", "i would suggest that",
    "it's worth mentioning that", "at the end of the day",
    "generally speaking", "in my opinion", "to be honest", "quite frankly",
    "needless to say", "as a matter of fact", "in conclusion",
]

STYLE_RULES = """WRITING STYLE (hard rules):
- Write like a real person, first person, plain and specific. No corporate-speak.
- Never use em-dashes or en-dashes (— or –) as asides, pauses, or emphasis. Use commas or periods.
- Banned words/phrases (never use any of these): Certainly, Absolutely, Essentially, Very, Really, In order to, Due to the fact that, It is important to note that, That being said, As an AI language model, I would suggest that, It's worth mentioning that, At the end of the day, Generally speaking, In my opinion, To be honest, Quite frankly, Needless to say, As a matter of fact, In conclusion.
- No robotic tone: vary sentence structure, no repetitive openers, no hedging, no over-explaining simple things, no formulaic phrasing.
- Keep it short. Say the thing and stop."""


def lint(text: str) -> list[str]:
    """Return a list of style violations found in text (empty = clean)."""
    violations = []
    low = text.lower()
    if "—" in text:
        violations.append("em-dash (—)")
    if "–" in text:
        violations.append("en-dash (–)")
    for w in _BANNED_WORDS:
        if re.search(rf"\b{w}\b", low):
            violations.append(f"banned word: {w}")
    for p in _BANNED_PHRASES:
        if p in low:
            violations.append(f"banned phrase: {p}")
    return violations


def scrub(text: str) -> str:
    """Mechanical cleanup fallback: strip banned items after a failed retry."""
    out = text.replace("—", ", ").replace("–", ", ")
    for p in _BANNED_PHRASES:
        out = re.sub(re.escape(p) + r",?\s*", "", out, flags=re.IGNORECASE)
    for w in _BANNED_WORDS:
        out = re.sub(rf"\b{w}\b,?\s*", "", out, flags=re.IGNORECASE)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([.,;])", r"\1", out)
    # sentence-start capitalization can break after strips; fix the easy case
    out = re.sub(r"(^|[.!?]\s+)([a-z])",
                 lambda m: m.group(1) + m.group(2).upper(), out)
    return out.strip()


def report_resume_library(directory: str = r"C:\JobRadar\resume_optimizer\output"):
    """One-time skim of *_data.json prose fields; prints violations only."""
    import glob
    import json
    import os
    hits = 0
    for path in sorted(glob.glob(os.path.join(directory, "*_data.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"{os.path.basename(path)}: unreadable ({e})")
            continue
        texts = [("summary", data.get("summary", ""))]
        for i, exp in enumerate(data.get("experience", [])):
            for j, b in enumerate(exp.get("bullets", [])):
                texts.append((f"experience[{i}].bullets[{j}]", b))
        for i, proj in enumerate(data.get("projects", [])):
            for j, b in enumerate(proj.get("bullets", [])):
                texts.append((f"projects[{i}].bullets[{j}]", b))
        for i, l in enumerate(data.get("leadership", [])):
            texts.append((f"leadership[{i}]", l))
        for field, text in texts:
            v = lint(text or "")
            if v:
                hits += 1
                print(f"{os.path.basename(path)} :: {field}: {', '.join(v)}")
    print(f"\n{hits} flagged prose fields" if hits else "all clean")


if __name__ == "__main__":
    report_resume_library()
