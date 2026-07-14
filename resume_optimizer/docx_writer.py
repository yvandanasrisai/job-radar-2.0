"""
Word (.docx) counterpart to pdf_writer.py — same JSON schema, same visual design.
Called by Claude Code directly — takes a JSON file path and produces a .docx.
"""
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

try:
    from resume_optimizer.textclean import prose, sanitize
except ImportError:  # running via make_docx.py (sys.path = this dir)
    from textclean import prose, sanitize

NAVY  = RGBColor(0x15, 0x26, 0x45)
GREY  = RGBColor(0x55, 0x55, 0x55)
BLACK = RGBColor(0x1a, 0x1a, 0x1a)

NAME    = "Vandana Sri Sai Yedla"
CONTACT = "vandanasrisaiyedla@gmail.com  |  (314) 486-5970  |  linkedin.com/in/vandana-yedla"

FONT = "Arial"

_NS = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_PPR_ORDER = ['pStyle', 'keepNext', 'keepLines', 'pageBreakBefore', 'framePr', 'widowControl',
              'numPr', 'suppressLineNumbers', 'pBdr', 'shd', 'tabs', 'suppressAutoHyphens',
              'kinsoku', 'wordWrap', 'overflowPunct', 'topLinePunct', 'autoSpaceDE', 'autoSpaceDN',
              'bidi', 'adjustRightInd', 'snapToGrid', 'spacing', 'ind', 'contextualSpacing',
              'mirrorIndents', 'suppressOverlap', 'jc', 'textDirection', 'textAlignment',
              'textboxTightWrap', 'outlineLvl', 'divId', 'cnfStyle', 'rPr', 'sectPr', 'pPrChange']
_TBLPR_ORDER = ['tblStyle', 'tblpPr', 'tblOverlap', 'bidiVisual', 'tblStyleRowBandSize',
                'tblStyleColBandSize', 'tblW', 'jc', 'tblCellSpacing', 'tblInd', 'tblBorders',
                'shd', 'tblLayout', 'tblCellMar', 'tblLook', 'tblCaption', 'tblDescription',
                'tblPrChange']
_TCPR_ORDER = ['cnfStyle', 'tcW', 'gridSpan', 'hMerge', 'vMerge', 'tcBorders', 'shd', 'noWrap',
               'tcMar', 'textDirection', 'tcFitText', 'vAlign', 'hideMark', 'headers', 'cellIns',
               'cellDel', 'cellMerge', 'tcPrChange']


def _insert_ordered(parent, new_el, order):
    """Insert new_el into parent at the schema-correct position for its tag."""
    tag = new_el.tag.replace(_NS, '')
    my_idx = order.index(tag)
    for child in parent:
        child_tag = child.tag.replace(_NS, '')
        if child_tag in order and order.index(child_tag) > my_idx:
            child.addprevious(new_el)
            return
    parent.append(new_el)


def _set_bottom_border(paragraph, color="AAAAAA", size=4, space=2):
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), str(size))
    bottom.set(qn('w:space'), str(space))
    bottom.set(qn('w:color'), color)
    pBdr.append(bottom)
    _insert_ordered(pPr, pBdr, _PPR_ORDER)


def _tight(paragraph, before=0, after=2):
    pf = paragraph.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = 1.05


def _run(paragraph, text, size=8, bold=False, italic=False, color=BLACK, font=FONT):
    r = paragraph.add_run(text)
    r.font.name = font
    r.font.size = Pt(size)
    r.bold = bold
    r.italic = italic
    r.font.color.rgb = color
    return r


def _para(doc, align=WD_ALIGN_PARAGRAPH.LEFT):
    p = doc.add_paragraph()
    p.alignment = align
    return p


def _section_header(doc, text):
    p = _para(doc)
    _tight(p, before=4, after=0)
    _run(p, text, size=9.5, bold=True, color=NAVY)
    rule = _para(doc)
    _tight(rule, before=0, after=3)
    _set_bottom_border(rule, color="152645", size=5, space=1)


def _two_col_row(doc, left_text, right_text, left_bold=True, size=8):
    table = doc.add_table(rows=1, cols=2)
    table.autofit = False
    table.columns[0].width = Inches(5.6)
    table.columns[1].width = Inches(1.75)
    for row in table.rows:
        row.cells[0].width = Inches(5.6)
        row.cells[1].width = Inches(1.75)
    # Remove table borders
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'none')
        el.set(qn('w:sz'), '0')
        el.set(qn('w:space'), '0')
        el.set(qn('w:color'), 'auto')
        borders.append(el)
    _insert_ordered(tblPr, borders, _TBLPR_ORDER)

    left_cell = table.rows[0].cells[0]
    left_cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
    lp = left_cell.paragraphs[0]
    _tight(lp, before=0, after=0)
    _run(lp, left_text, size=size, bold=left_bold, color=BLACK)

    right_cell = table.rows[0].cells[1]
    right_cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
    rp = right_cell.paragraphs[0]
    rp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _tight(rp, before=0, after=0)
    _run(rp, right_text, size=size, color=GREY)

    _zero_cell_margins(left_cell)
    _zero_cell_margins(right_cell)
    return table


def _zero_cell_margins(cell):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement('w:tcMar')
    for edge, val in (('top', 0), ('start', 0), ('bottom', 0), ('end', 0)):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:w'), str(val))
        el.set(qn('w:type'), 'dxa')
        tcMar.append(el)
    _insert_ordered(tcPr, tcMar, _TCPR_ORDER)


def _bullet(doc, text, size=8):
    p = doc.add_paragraph(style='List Bullet')
    _tight(p, before=0, after=1)
    p.paragraph_format.left_indent = Inches(0.18)
    for run in p.runs:
        run.text = ""
    _run(p, text, size=size, color=BLACK)
    return p


def write_docx(data: dict, output_path: str) -> str:
    doc = Document()

    section = doc.sections[0]
    section.left_margin = Inches(0.55)
    section.right_margin = Inches(0.55)
    section.top_margin = Inches(0.35)
    section.bottom_margin = Inches(0.35)

    normal = doc.styles['Normal']
    normal.font.name = FONT
    normal.font.size = Pt(8)

    # ── HEADER ──────────────────────────────────────────────────────────────
    p = _para(doc, WD_ALIGN_PARAGRAPH.CENTER)
    _tight(p, before=0, after=1)
    _run(p, NAME, size=14, bold=True, color=NAVY)

    p = _para(doc, WD_ALIGN_PARAGRAPH.CENTER)
    _tight(p, before=0, after=1)
    tagline = data.get("headline") or data.get("title", "")
    _run(p, sanitize(tagline), size=8.5, color=GREY)

    p = _para(doc, WD_ALIGN_PARAGRAPH.CENTER)
    _tight(p, before=0, after=2)
    _run(p, CONTACT, size=8, color=GREY)

    rule = _para(doc)
    _tight(rule, before=0, after=4)
    _set_bottom_border(rule, color="AAAAAA", size=4, space=2)

    # ── PROFESSIONAL SUMMARY ─────────────────────────────────────────────────
    _section_header(doc, "PROFESSIONAL SUMMARY")
    p = _para(doc)
    _tight(p, before=0, after=2)
    _run(p, prose(data.get("summary", "")), size=8)

    # ── TECHNICAL SKILLS ─────────────────────────────────────────────────────
    _section_header(doc, "TECHNICAL SKILLS")
    for grp in data.get("skills", []):
        p = _para(doc)
        _tight(p, before=0, after=1)
        _run(p, f"{sanitize(grp.get('category', ''))}: ", size=8, bold=True)
        _run(p, sanitize(grp.get("items", "")), size=8)

    # ── PROFESSIONAL EXPERIENCE ───────────────────────────────────────────────
    _section_header(doc, "PROFESSIONAL EXPERIENCE")
    for exp in data.get("experience", []):
        left = f"{sanitize(exp.get('title', ''))}  |  {sanitize(exp.get('company', ''))}"
        _two_col_row(doc, left, sanitize(exp.get("dates", "")))
        for b in exp.get("bullets", []):
            _bullet(doc, prose(b))
        sp = _para(doc)
        _tight(sp, before=0, after=2)

    # ── KEY PROJECTS ──────────────────────────────────────────────────────────
    _section_header(doc, "KEY PROJECTS")
    for proj in data.get("projects", []):
        tech = sanitize(proj.get("tech", ""))
        url = sanitize(proj.get("url", ""))
        name = sanitize(proj.get("name", ""))
        name_text = name + (f"   ({tech})" if tech else "")
        if url:
            _two_col_row(doc, name_text, url, left_bold=True)
        else:
            p = _para(doc)
            _tight(p, before=0, after=1)
            _run(p, name, size=8, bold=True)
            if tech:
                _run(p, f"   ({tech})", size=8, italic=True)
        for b in proj.get("bullets", []):
            _bullet(doc, prose(b))
        sp = _para(doc)
        _tight(sp, before=0, after=1)

    # ── LEADERSHIP & ACHIEVEMENTS ─────────────────────────────────────────────
    if data.get("leadership"):
        _section_header(doc, "LEADERSHIP & ACHIEVEMENTS")
        for b in data["leadership"]:
            _bullet(doc, prose(b))

    # ── EDUCATION ────────────────────────────────────────────────────────────
    _section_header(doc, "EDUCATION")
    for edu in data.get("education", []):
        _two_col_row(doc, sanitize(edu.get("degree", "")),
                     sanitize(edu.get("dates", "")))
        p = _para(doc)
        _tight(p, before=0, after=2)
        _run(p, sanitize(edu.get("school", "")), size=8)

    # ── CERTIFICATIONS ───────────────────────────────────────────────────────
    if data.get("certifications"):
        p = _para(doc)
        _tight(p, before=2, after=0)
        _run(p, "Certifications: ", size=8, bold=True, color=NAVY)
        _run(p, sanitize(data["certifications"]), size=8)

    doc.save(output_path)
    return output_path
