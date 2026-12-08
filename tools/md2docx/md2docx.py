#!/usr/bin/env python3
"""Convert a WRITING.md §4 Markdown document to a DESIGN.md §11.1 Word document.

    python3 tools/md2docx/md2docx.py runbook.md
    python3 tools/md2docx/md2docx.py runbook.md -o out.docx --doc-type "DR Runbook" --brand ibm

pandoc does the conversion with reference.docx (styles) and md2docx.lua (structure).
This script then adds what changes per document: the brand header, the footer
"<short title> · Page N", and US Letter page setup. No model tokens are involved.
"""
import argparse
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
MARK = REPO / "assets" / "brand" / "mark.png"
CFLT_IBM = REPO / "assets" / "brand" / "confluent-ibm-logo.png"  # "Confluent, an IBM Company" lockup, 1678 x 348 px
BRANDS = {"goodlabs": "GoodLabs Studio", "ibm": "IBM Confluent", "goodlabs+ibm": "GoodLabs Studio + IBM Confluent", "none": None}  # none: unbranded, no logo or brand name
MUTED = "5B6478"

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
RUN = f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:color w:val="{MUTED}"/><w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr>'
REL_IMG = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
REL_HDR = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"
REL_FTR = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer"


def image_run(rid, name, px_w, px_h, height_in, docpr_id):
    cy = int(height_in * 914400)
    cx = int(cy * px_w / px_h)
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{docpr_id}" name="{name}" descr="{name}"/><wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/>'
            '</wp:cNvGraphicFramePr><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="{name}.png"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>'
            f'<a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/>'
            f'<a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


def logo_run():
    # mark.png is 497 x 299 px; 0.45in tall in the header.
    return image_run("rIdMark", "GoodLabs mark", 497, 299, 0.45, 9001)


def cflt_ibm_run():
    return image_run("rIdCfltIbm", "Confluent an IBM Company", 1678, 348, 0.40, 9002)


def cobrand_runs():
    # GoodLabs mark, a raised "/", then the Confluent (an IBM Company) lockup, optically matched in height.
    # "/" in muted Arial 16pt, raised 11pt (w:position is half-points) so it sits mid-height between the logos.
    plus_rpr = (f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:color w:val="{MUTED}"/>'
                '<w:position w:val="22"/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr>')
    divider = f'<w:r>{plus_rpr}<w:t xml:space="preserve"> / </w:t></w:r>'
    return logo_run() + divider + cflt_ibm_run()


def header_xml(brand, doc_type):
    logo = {"goodlabs": logo_run, "ibm": cflt_ibm_run, "goodlabs+ibm": cobrand_runs}.get(brand, lambda: "")()
    # Unbranded and co-branded headers carry only the doc type: the co-brand logos already name both brands.
    text = f"\t{BRANDS[brand]} · {doc_type}" if brand in ("goodlabs", "ibm") else f"\t{doc_type}"
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {NS}><w:p><w:pPr>'
            '<w:tabs><w:tab w:val="right" w:pos="9360"/></w:tabs></w:pPr>'
            f'{logo}<w:r>{RUN}<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p></w:hdr>')


def field_runs(instr, placeholder):
    return (f'<w:r>{RUN}<w:fldChar w:fldCharType="begin"/></w:r><w:r>{RUN}<w:instrText xml:space="preserve"> {instr} </w:instrText></w:r>'
            f'<w:r>{RUN}<w:fldChar w:fldCharType="separate"/></w:r><w:r>{RUN}<w:t>{placeholder}</w:t></w:r>'
            f'<w:r>{RUN}<w:fldChar w:fldCharType="end"/></w:r>')


def footer_xml(short_title, of_pages=False):
    total = f'<w:r>{RUN}<w:t xml:space="preserve"> of </w:t></w:r>' + field_runs("NUMPAGES", "1") if of_pages else ""
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {NS}><w:p><w:pPr><w:jc w:val="right"/></w:pPr>'
            f'<w:r>{RUN}<w:t xml:space="preserve">{escape(short_title)} · Page </w:t></w:r>'
            + field_runs("PAGE", "1") + total + '</w:p></w:ftr>')


# Cover page and table of contents (--cover). Layout: logo, title, subtitle, accent rule, topic line,
# then "Prepared by", author and date at the foot, a page break, and a Word TOC field on page 2.
INK, ACCENT, RULE, GREY, LIGHT = "0E2841", "1E8BB8", "29B6E8", "595959", "808080"
COVER_ORGS = {"ibm": "Confluent Professional Services", "goodlabs": "GoodLabs Studio",
              "goodlabs+ibm": "GoodLabs Studio and Confluent Professional Services", "none": None}


def cover_para(text, size_pt, color, after, bold=False, before=0):
    b = "<w:b/><w:bCs/>" if bold else ""
    rpr = (f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{b}<w:color w:val="{color}"/>'
           f'<w:sz w:val="{int(size_pt * 2)}"/><w:szCs w:val="{int(size_pt * 2)}"/></w:rPr>')
    run = f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>' if text else ""
    return f'<w:p><w:pPr><w:spacing w:before="{before}" w:after="{after}"/><w:jc w:val="center"/></w:pPr>{run}</w:p>'


def toc_entries(doc):
    """Heading 1 and 2 texts, pre-filled into the TOC field so it reads correctly before Word refreshes it."""
    out = []
    for m in re.finditer(r'<w:p\b(?:(?!</w:p>).)*?<w:pStyle w:val="Heading([12])"\s*/>.*?</w:p>', doc, re.S):
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", m.group(0)))
        if text.strip():
            out.append((int(m.group(1)), text))
    return out


def cover_xml(brand, title, subtitle, topics, author, date, entries=()):
    logo = {"ibm": lambda: image_run("rIdCoverLogo", "Confluent an IBM Company", 1678, 348, 0.6, 9003),
            "goodlabs": lambda: image_run("rIdCoverLogo", "GoodLabs Studio", 497, 299, 0.9, 9003)}.get(brand, lambda: "")()
    org = COVER_ORGS[brand]
    parts = [f'<w:p><w:pPr><w:spacing w:before="1800" w:after="480"/><w:jc w:val="center"/></w:pPr>{logo}</w:p>',
             cover_para(title, 32, INK, 160, bold=True)]
    if subtitle:
        parts.append(cover_para(subtitle, 16, ACCENT, 360))
    parts.append(f'<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:color="{RULE}" w:sz="18" w:space="1"/></w:pBdr>'
                 '<w:spacing w:after="200"/><w:ind w:left="2600" w:right="2600"/><w:jc w:val="center"/></w:pPr></w:p>')
    if topics:
        parts.append(cover_para(" • ".join(topics), 11, GREY, 1400))
    parts.append(cover_para("", 11, GREY, 2400))
    if org:
        parts.append(cover_para(f"Prepared by {org}", 9.5, LIGHT, 120))
    if author:
        parts.append(cover_para(author, 9.5, LIGHT, 120))
    if date:
        parts.append(cover_para(date, 9.5, LIGHT, 0))
    parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    toc_title = (f'<w:p><w:pPr><w:spacing w:before="240" w:after="200"/></w:pPr><w:r><w:rPr>'
                 f'<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:b/><w:bCs/><w:color w:val="{INK}"/>'
                 '<w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr><w:t>Table of Contents</w:t></w:r></w:p>')
    begin = ('<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-2" \\h \\z \\u </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
    end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    entries = list(entries) or [(1, "Update this field in Word to build the table of contents.")]
    rows = []
    for k, (level, text) in enumerate(entries):
        b = "<w:b/><w:bCs/>" if level == 1 else ""
        rpr = f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{b}<w:sz w:val="21"/><w:szCs w:val="21"/></w:rPr>'
        ppr = (f'<w:pPr><w:spacing w:before="{120 if level == 1 and k else 0}" w:after="60"/>'
               f'<w:ind w:left="{0 if level == 1 else 360}"/></w:pPr>')
        rows.append(f'<w:p>{ppr}{begin if k == 0 else ""}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'
                    f'{end if k == len(entries) - 1 else ""}</w:p>')
    toc = "".join(rows)
    return "".join(parts) + toc_title + toc + '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


SECT = ('<w:sectPr><w:headerReference w:type="default" r:id="rIdMdHdr"/><w:footerReference w:type="default" r:id="rIdMdFtr"/>'
        '<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1296" w:right="1440" w:bottom="1296" w:left="1440" '
        'w:header="706" w:footer="706" w:gutter="0"/></w:sectPr>')


CITE = re.compile(r"[ \t]+(?:\[\d{1,2}\])+")
CITE_NOTE = ("Statements marked as our inference, policy, method or recommendation, or as a pilot result, are "
             "{org} field guidance rather than documented product behavior. Everything else comes from the "
             "Confluent and Apache Kafka documentation listed in the sources section.")


def strip_citations(md_text, org="GoodLabs Studio"):
    """Word copy without [n] markers. The Markdown keeps them as the audit trail.

    Removes " [n]" and " [n][m]" everywhere (prose, tables, code comments), drops a "Ref" column
    from tables that have one, and replaces a "Numbers in brackets ..." note with CITE_NOTE.
    """
    out, table_drop = [], None
    for line in md_text.split("\n"):
        if line.startswith("|"):
            cells = line.strip().strip("|").split("|")
            if table_drop is None:
                names = [c.strip().strip("*") for c in cells]
                table_drop = names.index("Ref") if "Ref" in names else -1
            if table_drop >= 0 and len(cells) > table_drop:
                del cells[table_drop]
                line = "|" + "|".join(cells) + "|"
        else:
            table_drop = None
        if line.startswith("Numbers in brackets"):
            line = CITE_NOTE.format(org=org)
        out.append(CITE.sub("", line))
    return "\n".join(out)


def title_of(md_text):
    m = re.search(r"^# (.+)$", md_text, re.M)
    return m.group(1).strip() if m else "Document"


def default_doc_type(title):
    t = title.lower()
    for word, label in (("runbook", "Runbook"), ("design", "Solution Design"), ("guide", "Guide"), ("proposal", "Proposal")):
        if word in t:
            return label
    return "Document"


def style_table(m):
    """Header row paragraphs get Table Header, the rest Table Text (pandoc uses Compact)."""
    tbl = m.group(0)
    rows = re.split(r"(?=<w:tr[ >])", tbl)
    out = []
    for row in rows:
        style = "TableHeader" if "<w:tblHeader" in row else "TableText"
        out.append(row.replace('<w:pStyle w:val="Compact" />', f'<w:pStyle w:val="{style}" />')
                      .replace('<w:pStyle w:val="Compact"/>', f'<w:pStyle w:val="{style}"/>'))
    return "".join(out)


def postprocess(docx, brand, doc_type, short_title, cover=None):
    with zipfile.ZipFile(docx) as zin:
        files = {n: zin.read(n) for n in zin.namelist() if not n.endswith("/")}

    doc = files["word/document.xml"].decode()
    doc = re.sub(r"<w:tbl>.*?</w:tbl>", style_table, doc, flags=re.S)
    doc = re.sub(r"<w:sectPr\b.*?</w:sectPr>(?=\s*</w:body>)", "", doc, flags=re.S)
    sect = SECT.replace("<w:pgSz", "<w:titlePg/><w:pgSz") if cover else SECT
    doc = doc.replace("</w:body>", sect + "</w:body>")
    if cover:
        # The cover carries the byline, so drop the body's metadata line, then put the cover first.
        doc = re.sub(r'<w:p>(?:(?!</w:p>).)*?<w:pStyle w:val="Metadata"\s*/>.*?</w:p>', "", doc, count=1, flags=re.S)
        doc = re.sub(r"(<w:body>)", lambda m: m.group(1) + cover_xml(brand, entries=toc_entries(doc), **cover), doc, count=1)
        st = files["word/settings.xml"].decode()
        if "w:updateFields" not in st:  # Word offers to refresh the TOC and page count on open
            st = re.sub(r"(<w:settings\b[^>]*>)", r'\1<w:updateFields w:val="true"/>', st, count=1)
        files["word/settings.xml"] = st.encode()
    files["word/document.xml"] = doc.encode()

    files["word/header-md2docx.xml"] = header_xml(brand, doc_type).encode()
    files["word/footer-md2docx.xml"] = footer_xml(short_title, of_pages=bool(cover)).encode()
    imgs = []
    if brand in ("goodlabs", "goodlabs+ibm"):
        imgs.append(("rIdMark", "md2docx-mark.png", MARK))
    if brand in ("ibm", "goodlabs+ibm"):
        imgs.append(("rIdCfltIbm", "md2docx-confluent-ibm.png", CFLT_IBM))
    for _, fname, path in imgs:
        files[f"word/media/{fname}"] = path.read_bytes()
    if imgs:
        files["word/_rels/header-md2docx.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="{rid}" Type="{REL_IMG}" Target="media/{fname}"/>' for rid, fname, _ in imgs)
            + '</Relationships>').encode()

    rels = files["word/_rels/document.xml.rels"].decode()
    cover_logo = {"ibm": CFLT_IBM, "goodlabs": MARK}.get(brand) if cover else None
    if cover_logo:
        files["word/media/md2docx-cover-logo.png"] = cover_logo.read_bytes()
        rels = rels.replace("</Relationships>", f'<Relationship Id="rIdCoverLogo" Type="{REL_IMG}" '
                            'Target="media/md2docx-cover-logo.png"/></Relationships>')
    rels = rels.replace("</Relationships>",
                        f'<Relationship Id="rIdMdHdr" Type="{REL_HDR}" Target="header-md2docx.xml"/>'
                        f'<Relationship Id="rIdMdFtr" Type="{REL_FTR}" Target="footer-md2docx.xml"/></Relationships>')
    files["word/_rels/document.xml.rels"] = rels.encode()

    ct = files["[Content_Types].xml"].decode()
    add = ('<Override PartName="/word/header-md2docx.xml" '
           'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
           '<Override PartName="/word/footer-md2docx.xml" '
           'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>')
    if 'Extension="png"' not in ct:
        add += '<Default Extension="png" ContentType="image/png"/>'
    files["[Content_Types].xml"] = ct.replace("</Types>", add + "</Types>").encode()

    # Rewrite without directory entries (Word on co-editing services rejects them).
    tmp = docx.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        order = ["[Content_Types].xml"] + [n for n in files if n != "[Content_Types].xml"]
        for n in order:
            zout.writestr(n, files[n])
    tmp.replace(docx)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("markdown", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="default: same name, .docx")
    ap.add_argument("--brand", choices=sorted(BRANDS), default="ibm",
                    help="issuing brand (default ibm: Confluent Professional Services; goodlabs only when asked)")
    ap.add_argument("--doc-type", help='header label, e.g. "DR Runbook" (default: from the title)')
    ap.add_argument("--short-title", help="footer text (default: the title up to its first colon)")
    ap.add_argument("--strip-citations", action="store_true",
                    help="remove [n] citation markers and any Ref column from the Word copy (the .md keeps them)")
    ap.add_argument("--cover", metavar="TITLE", help="add a cover page with this title, and a table of contents on page 2")
    ap.add_argument("--cover-subtitle", help="cover subtitle line")
    ap.add_argument("--cover-topics", help='cover topic line, items separated by ";"')
    ap.add_argument("--cover-author", help="author line under 'Prepared by <brand org>'")
    ap.add_argument("--cover-date", help='cover date, e.g. "December 2026"')
    args = ap.parse_args()

    ref = HERE / "reference.docx"
    if not ref.exists():  # rebuilt from build_reference.py if missing
        subprocess.run([sys.executable, str(HERE / "build_reference.py")], check=True)

    # A client folder holds a symlink to the repo's .md. Read the real file (and its figures),
    # but write the .docx next to the path given, so Word documents stay in the client folder.
    given = args.markdown.absolute()
    md = given.resolve()
    out = (args.output or given.with_suffix(".docx")).absolute()
    title = title_of(md.read_text())
    short_title = args.short_title or title.split(":")[0].strip()
    doc_type = args.doc_type or default_doc_type(title)

    text = md.read_text()
    if args.strip_citations:
        text = strip_citations(text, COVER_ORGS.get(args.brand) or "the authors'")
    subprocess.run([
        "pandoc", "-", "-f", "markdown-raw_html-smart-tex_math_dollars", "-t", "docx", "-o", str(out),
        "--reference-doc", str(HERE / "reference.docx"),
        "--lua-filter", str(HERE / "md2docx.lua"),
        "--resource-path", f"{md.parent}:{given.parent}",
        "--syntax-highlighting=none",
    ], input=text, text=True, check=True)
    cover = None
    if args.cover:
        cover = {"title": args.cover, "subtitle": args.cover_subtitle, "author": args.cover_author, "date": args.cover_date,
                 "topics": [t.strip() for t in (args.cover_topics or "").split(";") if t.strip()]}
    postprocess(out, args.brand, doc_type, short_title, cover)
    print("wrote", out)


if __name__ == "__main__":
    sys.exit(main())
