from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
)
from reportlab.lib.colors import HexColor

try:
    from resume_optimizer.textclean import prose as _prose, sanitize as _sanitize
except ImportError:  # running via make_pdf.py (sys.path = this dir)
    from textclean import prose as _prose, sanitize as _sanitize

# Colors matched to vandana Data Scientist.pdf
NAVY  = HexColor("#152645")   # name + section headers + divider lines
GREY  = HexColor("#555555")   # tagline, dates, contact
BLACK = HexColor("#1a1a1a")   # body text

NAME    = "Vandana Sri Sai Yedla"
EMAIL       = "vandanasrisaiyedla@gmail.com"
PHONE       = "(314) 486-5970"
LINKEDIN_URL  = "https://linkedin.com/in/vandana-yedla"
LINKEDIN_TEXT = "linkedin.com/in/vandana-yedla"

_LINK_COLOR = "#152645"  # matches NAVY, keeps hyperlinks from looking like generic blue web links

CONTACT = (
    f'<a href="mailto:{EMAIL}" color="{_LINK_COLOR}">{EMAIL}</a>'
    f'  |  {PHONE}  |  '
    f'<a href="{LINKEDIN_URL}" color="{_LINK_COLOR}">{LINKEDIN_TEXT}</a>'
)


def _styles(scale: float = 1.0):
    z = scale  # one-page enforcement shrinks type slightly when content overflows
    return {
        # Header block — centered
        "name":    ParagraphStyle("name",    fontSize=14,  fontName="Helvetica-Bold", textColor=NAVY,  alignment=TA_CENTER, spaceAfter=2),
        "tagline": ParagraphStyle("tagline", fontSize=8.5, fontName="Helvetica",      textColor=GREY,  alignment=TA_CENTER, spaceAfter=1),
        "contact": ParagraphStyle("contact", fontSize=8,   fontName="Helvetica",      textColor=GREY,  alignment=TA_CENTER, spaceAfter=2),
        # Section headers — left-aligned, navy bold
        "hdr":     ParagraphStyle("hdr",     fontSize=9*z, fontName="Helvetica-Bold", textColor=NAVY,  spaceBefore=3*z, spaceAfter=0),
        # Body text
        "body":    ParagraphStyle("body",    fontSize=8*z, fontName="Helvetica",      textColor=BLACK, leading=10.5*z, spaceAfter=1),
        # Bullet points — slightly indented
        "bullet":  ParagraphStyle("bullet",  fontSize=8*z, fontName="Helvetica",      textColor=BLACK, leading=10.5*z, leftIndent=12, firstLineIndent=-9, spaceAfter=0.5),
        # Two-column row helpers
        "bold_l":  ParagraphStyle("bold_l",  fontSize=8*z, fontName="Helvetica-Bold", textColor=BLACK, leading=10.5*z),
        "date_r":  ParagraphStyle("date_r",  fontSize=8*z, fontName="Helvetica",      textColor=GREY,  leading=10.5*z, alignment=TA_RIGHT),
    }


def _top_rule(story):
    """Thin rule separating the header from the body — lighter than section rules."""
    story.append(HRFlowable(width="100%", thickness=0.5, color=HexColor("#aaaaaa"), spaceBefore=2, spaceAfter=4))


def _section_rule(story):
    """Navy underline that sits directly below each section header."""
    story.append(HRFlowable(width="100%", thickness=0.6, color=NAVY, spaceBefore=1, spaceAfter=3))


def _two_col(left_para, right_para):
    t = Table([[left_para, right_para]], colWidths=["75%", "25%"])
    t.setStyle(TableStyle([
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING",   (0, 0), (-1, -1), 0),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 0),
        ("TOPPADDING",    (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))
    return t


def write_pdf(data: dict, output_path: str) -> str:
    """Render the resume, enforcing the one-page rule: if content overflows,
    rebuild with progressively tighter type until it fits a single page."""
    for scale in (1.0, 0.96, 0.92, 0.88, 0.84):
        pages = _build(data, output_path, scale)
        if pages <= 1:
            break
    return output_path


def _build(data: dict, output_path: str, scale: float) -> int:
    s = _styles(scale)
    doc = SimpleDocTemplate(
        output_path, pagesize=letter,
        leftMargin=0.55*inch, rightMargin=0.55*inch,
        topMargin=0.35*inch,  bottomMargin=0.35*inch,
    )
    story = []

    # ── HEADER ──────────────────────────────────────────────────────────────
    story.append(Paragraph(NAME, s["name"]))
    tagline = data.get("headline") or data.get("title", "")
    story.append(Paragraph(_sanitize(tagline), s["tagline"]))
    story.append(Paragraph(CONTACT, s["contact"]))
    _top_rule(story)

    # ── PROFESSIONAL SUMMARY ─────────────────────────────────────────────────
    story.append(Paragraph("PROFESSIONAL SUMMARY", s["hdr"]))
    _section_rule(story)
    story.append(Paragraph(_prose(data.get("summary", "")), s["body"]))

    # ── TECHNICAL SKILLS ─────────────────────────────────────────────────────
    story.append(Paragraph("TECHNICAL SKILLS", s["hdr"]))
    _section_rule(story)
    for grp in data.get("skills", []):
        cat = _sanitize(grp.get("category", ""))
        items = _sanitize(grp.get("items", ""))
        story.append(Paragraph(f"<b>{cat}:</b> {items}", s["body"]))

    # ── PROFESSIONAL EXPERIENCE ───────────────────────────────────────────────
    story.append(Paragraph("PROFESSIONAL EXPERIENCE", s["hdr"]))
    _section_rule(story)
    for exp in data.get("experience", []):
        title = _sanitize(exp.get("title", ""))
        company = _sanitize(exp.get("company", ""))
        dates = _sanitize(exp.get("dates", ""))
        story.append(_two_col(
            Paragraph(f"<b>{title}</b>  |  {company}", s["bold_l"]),
            Paragraph(dates, s["date_r"]),
        ))
        for b in exp.get("bullets", []):
            story.append(Paragraph(f"• {_prose(b)}", s["bullet"]))
        story.append(Spacer(1, 2))

    # ── KEY PROJECTS ──────────────────────────────────────────────────────────
    story.append(Paragraph("KEY PROJECTS", s["hdr"]))
    _section_rule(story)
    for proj in data.get("projects", []):
        tech  = _sanitize(proj.get("tech", ""))
        url   = proj.get("url", "")
        name  = _sanitize(proj.get("name", ""))
        label = f"<b>{name}</b>   <i>({tech})</i>" if tech else f"<b>{name}</b>"
        if url:
            href = url if url.startswith(("http://", "https://")) else f"https://{url}"
            url_link = f'<a href="{href}" color="{_LINK_COLOR}">{_sanitize(url)}</a>'
            story.append(_two_col(
                Paragraph(label, s["body"]),
                Paragraph(url_link, s["date_r"]),
            ))
        else:
            story.append(Paragraph(label, s["body"]))
        for b in proj.get("bullets", []):
            story.append(Paragraph(f"• {_prose(b)}", s["bullet"]))
        story.append(Spacer(1, 1))

    # ── LEADERSHIP & ACHIEVEMENTS ─────────────────────────────────────────────
    if data.get("leadership"):
        story.append(Paragraph("LEADERSHIP & ACHIEVEMENTS", s["hdr"]))
        _section_rule(story)
        for b in data["leadership"]:
            story.append(Paragraph(f"• {_prose(b)}", s["bullet"]))

    # ── EDUCATION ────────────────────────────────────────────────────────────
    story.append(Paragraph("EDUCATION", s["hdr"]))
    _section_rule(story)
    for edu in data.get("education", []):
        story.append(_two_col(
            Paragraph(f"<b>{_sanitize(edu.get('degree', ''))}</b>", s["bold_l"]),
            Paragraph(_sanitize(edu.get("dates", "")), s["date_r"]),
        ))
        story.append(Paragraph(_sanitize(edu.get("school", "")), s["body"]))

    # ── CERTIFICATIONS (appended to education block) ──────────────────────────
    if data.get("certifications"):
        story.append(Spacer(1, 3))
        story.append(Paragraph(
            f"<b>Certifications:</b> {_sanitize(data['certifications'])}", s["body"]
        ))

    doc.build(story)
    return doc.page
