# md2docx

Converts a Markdown document written to `WRITING.md` §4 into a Word document laid out to `DESIGN.md` §11.1. It uses pandoc and no model tokens, so the Markdown first pass becomes a Word document in about a second.

```bash
brew install pandoc        # once
python3 tools/md2docx/md2docx.py path/to/doc.md                      # writes path/to/doc.docx
python3 tools/md2docx/md2docx.py doc.md --doc-type "DR Runbook"      # header label
python3 tools/md2docx/md2docx.py doc.md --brand goodlabs             # GoodLabs Studio mark + header text (opt-in; the default is --brand ibm)
python3 tools/md2docx/md2docx.py doc.md --brand none -o doc-unbranded.docx  # unbranded: header is the doc type only, no logo
python3 tools/md2docx/md2docx.py doc.md --brand goodlabs+ibm -o doc-cobranded.docx  # GoodLabs mark + Confluent (an IBM Company) logo
python3 tools/md2docx/md2docx.py doc.md --short-title "DR runbook"   # footer text
python3 tools/md2docx/md2docx.py doc.md --brand ibm --cover "One-Click DR Reference Guide" \
  --cover-subtitle "Confluent Cloud Automatic Failover over PrivateLink" \
  --cover-topics "Architecture; Eligibility; Failover runbook" --cover-author "Name" --cover-date "December 2026"
  # cover page (brand logo, title, subtitle, accent rule, topic line, "Prepared by <brand org>", author, date)
  # and a table of contents on page 2; the body's metadata line moves to the cover, the footer adds "of N"
```

The issuing brand defaults to `ibm` (Confluent (an IBM Company) logo, "IBM Confluent" header text, "Confluent Professional Services" on the cover). Pass `--brand goodlabs` only for GoodLabs-issued documents, including every rebuild of a document already issued as GoodLabs.

The header label comes from the title by default ("runbook" gives "Runbook"). The footer text is the title up to its first colon.

**Client folders.** Run it on the client folder's symlink to the repo `.md` (see `bin/client-link`). It reads the real file and its figures from the repo and writes the `.docx` next to the symlink, so the Word document is a real file in the client folder and nothing is built inside the repo:

```bash
python3 tools/md2docx/md2docx.py ~/GoodLabs/<Client>/cc-automatic-failover-privatelink-reference-architecture.md --doc-type "Reference Architecture"
```

## What the Markdown needs

| Markdown | Word |
|---|---|
| `**ALL CAPS EYEBROW**` on the first line (optional) | Eyebrow above the title |
| `# Title` (first line, or straight after the eyebrow) | Title, 20pt bold |
| The paragraph after it | Metadata line |
| A paragraph that is only `**ALL CAPS TEXT**` anywhere else | Eyebrow above the next heading (`STATE 1 · STEADY STATE`) |
| `## 1. Section`, `### 1.1 Subsection` | Heading 1, Heading 2 |
| A paragraph that is only `**Label**` | Run-in label |
| Pipe table, first column in `**bold**` | Ink header row, bordered cells, full text width; column widths come from the content |
| `> **Recommendation for the platform team:** … To test: …` | Callout with the blue left bar |
| Fenced code block with a language | Shaded Consolas block |
| `![Figure 1](figs/fig1.png)` then `*Figure 1. Caption.*` on the next line, with or without a blank line between | Centered figure at full text width with a centered italic caption |

## Files

- `md2docx.py` runs pandoc, then adds the brand header, the `<short title> · Page N` footer and US Letter page setup.
- `md2docx.lua` is the pandoc filter: it handles the title and metadata line, shifts headings, and sets labels, figures and table widths.
- `build_reference.py` builds `reference.docx` (the styles) from pandoc's default. It is committed with the tool and rebuilt automatically if missing. Re-run it after a `DESIGN.md` §11.1 change.

There is no PDF step: export from Word.

**Cover page and contents (`--cover`).** The cover has no header or footer. Its "Prepared by" line follows `--brand`: `ibm` gives Confluent Professional Services, `goodlabs` gives GoodLabs Studio. Page 2 is a Word TOC field (Heading 1 and 2), pre-filled with the section names. Word asks to update fields on open, and that fills in the page numbers.

**Citations (`--strip-citations`).** Removes `[n]` markers (prose, tables and code comments) and any `Ref` column from the Word copy, and replaces a "Numbers in brackets ..." note with a line saying which statements are ours and that the rest comes from the listed documentation. The `.md` keeps its citations as the audit trail for re-checking claims.
