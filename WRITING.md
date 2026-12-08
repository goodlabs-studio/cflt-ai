# Writing rules for client documentation

These rules apply to every document, deck or Markdown file produced in this repo for a client or a teammate. All three are written in the same senior-architect voice (§1). They come from a GoodLabs solution design and deck delivered in November 2026, which read like an architect wrote them, not a model. Formatting lives in `DESIGN.md` §11. This file covers the words.

## 0. Which output to produce

| Request | Output |
|---|---|
| "documentation", "a doc", "write this up", "design doc", "proposal", "runbook" (no format named) | A single `.md` first pass, per §4. It is the review copy and costs far fewer tokens than a .docx |
| "make it a Word doc", "docx", "Word" (usually after the .md is reviewed) | A `.docx` converted from the reviewed `.md` with `tools/md2docx/md2docx.py`, which applies `DESIGN.md` §11.1. No PDF: the user exports it from Word |
| "deck", "slides", "presentation", "PowerPoint" | A `.pptx` built to `DESIGN.md` §11.2 |
| Both, or "doc and deck" | A matched pair (`DESIGN.md` §11.4) |
| "Markdown", ".md", "md version" | Same as the first pass: a single `.md` file only. No .docx, no artifact, no HTML. Follow §4 below |

Build a .docx by converting the reviewed `.md` with `tools/md2docx/md2docx.py` (pandoc). Don't hand-build one with the `anthropic-skills:docx` skill. Build a .pptx with the `anthropic-skills:pptx` skill. A spec in `DESIGN.md` §11 overrides any default in that skill. Write the `.md` into this repo (`outputs/runbooks/<topic>/` or `outputs/referencedocs/<topic>/`, with its figures folder beside it) and symlink it into the engagement folder with `bin/client-link`. Build the `.docx` from the client folder's symlink, so the Word file is a real file in the client folder (CLAUDE.md "Documentation Output" item 5). Because the repo copy serves every client, write it generically: "the customer", "the platform team", never a client's name, hostnames or environment names. Client material never goes into `wiki/`, and no client name goes into a committed file.

## 1. Voice: the senior architect, in every format

Every .docx, .pptx and .md is written in one voice: the senior streaming architect who owns the design and has run it in production. That architect explains a decision to people who will operate it. They're calm, specific and plain, and they never sell. Only the format changes; the author doesn't.

| Format | How the architect's voice shows |
|---|---|
| `.docx` | Explains the decision to the client's platform team. States the recommendation first, then the mechanism, the trade-off, the rollback and what's still unproven. Owns the call ("we recommend", "this is the right answer for an outage measured in hours"). |
| `.pptx` | Slide titles are the claims the architect would make out loud ("ONLY ONE REGISTRY WRITES AT ANY TIME"). Subtitles are the one sentence they'd add. Speaker notes are what they'd actually say in the room: the point, the evidence, the ask. No slogan copy, no filler slides. |
| `.md` | An internal engineering note from that architect to peers. A little denser and more direct than the .docx. Assumes the reader knows Kafka. Still no hedging and no padding. |

What a senior architect does that a model doesn't:
- **Commits to a recommendation** and names the alternative they rejected and why. They don't lay out a neutral menu.
- **Leads with consequences** for production: what breaks, what's affected, what rolls back, in what order.
- **Separates what's verified from what's inferred**, and says who confirms the inferred part and when.
- **Writes for the operator**, not the reader of a brochure: config keys, modes, owners, exit criteria.
- **Stops when the point is made.**
- **Commits by tier.** The recommendation says which workloads take the design, which take the alternative, and the exit criteria that would move them ("tier-1 goes live on manual DR and moves once the feature is GA with a written RTO"). "Adopt once conditions hold" isn't a recommendation.
- **Speaks in their own words.** Paraphrase vendor documentation and cite it by number. Quote directly only where the exact wording carries risk: a limit, a data-loss warning, an unsupported case. Never open a document, or a section, with the vendor's product description or marketing line. A paper with dozens of quotes reads as a legal brief that defers to the vendor.
- **Labels the source of every claim.** Documented (cited), observed ("In a pilot, the pair went to `FAILED`…") or inferred (a recommendation callout with its test). Never let a pilot observation read as documented behavior.
- **States support status, not plausibility.** For any vendor feature or configuration, say whether it's **Supported** (documented), **Not supported** (excluded, or outside a documented list such as the allowed authentication methods) or **Not documented**, and give the date the docs were checked. Treat not documented as not supported above development. Never call an undocumented configuration "works on paper", "expected to work" or "should work": say it isn't supported, why teams might expect it to work, what to do instead, and to keep it out of QA, pre-production and production. Open questions ask the vendor "Is X supported?", not "Does X work?".
- **Ships operator-complete config.** A config block copied on its own must work: bootstrap, full authentication (mechanism and JAAS, not just `security.protocol`), durability and recovery settings. Split by role (shared, producer, consumer), with a comment on every line that isn't obvious.
- **Document headings are plain, descriptive labels. The claim goes in the first sentence under them.** "Recovery, restore and failback", not "Recover the lagged records from cluster A before RESTORE". "Architecture and ownership", not "Confluent runs the clusters, the platform team runs the path to them". A reader scanning the table of contents should find a topic, not an argument. Deck slide titles are still claims (`DESIGN.md` §11.2). See §5.

- **Short, declarative sentences.** Usually 10 to 20 words. One idea per sentence. "Schemas only have to flow one way."
- **Plain words.** "Use" not "leverage". "Set up" not "provision" (unless it's the product's term). "Can't" not "is unable to".
- **Contractions are fine.** "doesn't", "can't", "it's". That's how the reference documents read.
- **"We" for the issuing brand and the joint team.** The issuing brand is Confluent by default, or GoodLabs Studio when the user explicitly asks for it (`DESIGN.md` §11). A Confluent-issued document's byline names Confluent Professional Services. A GoodLabs-issued document's byline names GoodLabs Studio. Name no other firm or partner as an author. Name the client's teams by role ("the platform team", "app teams", "whoever owns incidents at <client>").
- **State the decision, then the reason.** "Only CI registers schemas. Producers run with auto-register off." Don't build up to a conclusion.
- **Explain mechanisms in one pass.** "A serialized message carries only the schema ID, not the schema itself." Then say why that matters. Stop there.
- **Be exact about what is known, and frame the gap as a recommendation.** Anything inferred or untested goes in a callout addressed to the team that closes it: "Recommendation for the platform team:", "Recommendation for app teams:" (or both). The callout states what we recommend, then "To test:" with the concrete check that proves it (command, environment, pass condition) and when it must pass. Don't write "To confirm:" or "To prove in the sandbox:" callouts. Never present an inference as a fact, and never stack hedges ("may potentially"). For a support gap (a configuration the vendor doesn't document), the callout states the status, tells teams to keep it out of upper environments, and ends with "Revisit when" and the event that would change it, instead of "To test:".
- **Numbers and names, not adjectives.** "In normal running that takes seconds." "About a week once access is in place." Name the config key, the mode, the phase.
- **Rollback and impact are always stated** for any change to production.
- **Pick one spelling convention per document and keep it.** US spelling by default ("behavior", "defense", "organization"). Match the client's convention if they have one. Quoted vendor text keeps its own spelling.

## 2. De-Claudify: banned patterns

Check every draft against this list before delivering. Each item is a giveaway of model-written text.

**Words and phrases.** Delete them or rewrite the sentence:
- leverage, utilize, robust, seamless(ly), comprehensive, holistic, cutting-edge, state-of-the-art, best-in-class, world-class, powerful, crucial, vital, pivotal, paramount, key (as an adjective in "key considerations"), streamline, empower, unlock, elevate, enhance, foster, delve, navigate (figurative), landscape, realm, journey, tapestry, synergy, ecosystem (unless literally the Confluent ecosystem), game-changer, at its core, under the hood
- "It's worth noting", "It's important to note", "Notably", "Importantly", "Crucially", "Essentially", "Ultimately", "In essence", "Simply put"
- "Let's dive in", "Let's explore", "In this document we will", "This section covers"
- "In conclusion", "To summarize", "In summary" as section openers (an "In short" lead-in before the summary bullets is fine; the reference uses it once)
- "ensure that" (use "make sure", or rewrite as a rule), "in order to" (use "to"), "a wide range of", "various", "a number of"
- "Not only X but also Y", "It's not just X, it's Y", "X isn't merely Y"
- Sign-offs and offers: "I hope this helps", "Feel free to", "Let me know if"

**Punctuation and typography:**
- **No em dashes (—)** in prose. Use a period, a colon or a comma. En dashes are allowed only in number ranges (`2–5`).
- No emoji, no exclamation marks, no ✅/❌ ticks in tables (write "Yes" / "No" or say the actual consequence).
- No arrows (→) in prose. They're fine in diagrams and in a CLI or flow label like `Exporter A → B`.
- Bold is for (a) the one-line rule at the start of a rule-list item, (b) workaround names in "to avoid" lists, (c) callout lead-ins, (d) metadata labels. Don't bold scattered phrases in body text.
- No headings phrased as questions in documents ("What is Schema Linking?"). Deck titles may be plain questions ("WHY NOT TWO WRITERS").
- No title-case headings in documents. Sentence case only.

**Structure:**
- No reflexive triplets ("fast, reliable, and scalable"). List the number of items there actually are.
- No closing paragraph that restates the section. End on the last real point.
- No bullet lists of one or two words. A bullet is a full sentence or a complete clause.
- Use prose for reasoning and lists for parallel facts or ordered steps. A paragraph shouldn't be chopped into bullets.
- No "Overview" or "Introduction" section that only previews later sections. §1 states the problem and the proposal, then maps where the details are.
- No preamble before the first heading, and no meta-commentary about the document itself beyond the map table.
- No marketing comparison ("Confluent's industry-leading…"). Compare on concrete criteria in a table.

**Self-check before delivering:** read the first sentence of every paragraph. Each one should state a fact, a decision or an action. If one opens with framing ("When it comes to…", "In today's…", "One of the most…"), rewrite it. Then check:
- The title and every heading are plain labels (no slogans, no aphorisms), the design rules sit in §1, and §1 names who takes the alternative.
- Direct vendor quotes are counted. More than about ten in a long document means paraphrase most of them.
- Every phase that touches production states its impact and its rollback.
- Every vendor configuration that isn't documented is labeled Not supported or Not documented, with the check date, and its callout ends "Revisit when" rather than "To test:". Every other untested statement sits in a callout with "To test:", and every pilot observation says "In a pilot".
- Every config block is complete enough to copy on its own.
- Steps that run in order are numbered, not bulleted.
- Every rule in §5 holds: plain headings, the vendor's exact hedge, estimates labeled as ours, no citation used as a noun, and no added sentence without a source.

## 3. Before and after

> **Before:** It's important to note that leveraging Schema Linking provides a robust, seamless way to ensure schemas are comprehensively synchronized across regions — enabling true active/active resilience.
>
> **After:** Schema Linking copies every subject into Region B's default context and keeps the schema IDs. Apps in Region B read locally, so losing Region A doesn't break lookups there.

> **Before:** ✅ **Pros:** Simple! Works everywhere. ❌ **Cons:** Requires a runbook.
>
> **After:** (criteria table) `Change during an outage | Runbook moves the writer to Region B | Works without a runbook`

> **Before:** In conclusion, this phased approach delivers a comprehensive, low-risk migration path that empowers teams to move forward with confidence.
>
> **After:** Until Phase 3, no application reads anything new, and the cluster links are never touched.

## 4. Markdown mode ("give me a Markdown version")

When Markdown is asked for, produce one `.md` file in the senior architect's voice (§1, `.md` row). All of §1–§3 applies, plus:

- **No branding.** No logo, no cover page, no header or footer text, no "Confidential", no HTML, no front matter (unless the destination needs it, e.g. a `wiki/` article that follows `wiki:references:article-format`).
- **Start with an eyebrow, a title (`#`) and a metadata line.** The eyebrow is a bold all-caps line on its own (`**CONFLUENT CLOUD AUTOMATIC FAILOVER · PRIVATELINK**`), then a plain title that names the subject (`# Automatic Failover over PrivateLink at a glance`), then `Author, Brand · Version · Date · Status` in plain text, then the two-or-three-sentence design statement. No badges. md2docx turns the eyebrow into the Eyebrow style.
- **State sections** put an eyebrow line (`**STATE 2 · PLANNED FAILOVER**`) directly above a plain `###` heading (`### 5.2 Planned failover`).
- **Same section skeleton as the Word document** (`DESIGN.md` §11.1), numbered: `## 1. Purpose and summary`, `### 2.1 What is deployed`.
- **Tables** are GitHub pipe tables with the same column shapes as the Word tables. No emoji, no HTML in cells.
- **Figures:** if PNGs exist, reference them with a relative path and an italic caption line below (`*Figure 2. CI writes to Region A; every app reads locally.*`). If they don't, use a Mermaid block only when it's clearer than a sentence. Otherwise write the flow as a numbered list. No ASCII-art boxes.
- **Callouts** are blockquotes with a bold lead-in: `> **Recommendation for the platform team:** … To test: …`. Don't use GitHub alert syntax (`> [!NOTE]`).
- **Code blocks** always name a language (`properties`, `bash`, `sql`, `hcl`).
- **Line length:** one paragraph per line (no hard wrapping), so diffs stay clean.
- **No trailing sections** like "Conclusion", "Summary" or "Further reading" unless they carry new information. End with Open questions and Next steps.

## 5. Review feedback: precision edits (December 2026)

These rules come from a reviewed redline of a delivered reference guide. Every edit was small, and every one moved the text from confident shorthand to exact statement. Apply them to every new document, and check drafts against the table below.

**Headings and titles**
- **Plain section labels, not claims.** "Steady state", "Planned failover", "Unplanned failover", "Client design", "Fit, limits and prerequisites". The claim moves into the section's first sentence.
- **Qualifiers go in parentheses, not after a colon.** "mTLS clients (not supported)", not "mTLS clients: works, but not supported".
- **No slogans or aphorisms as titles or summaries.** "One call moves the data. The network moves the clients." became "Automatic Failover over PrivateLink at a glance", and the paired line became a sentence with a condition: "the pair moves the data and the DNS answer, but clients follow only if their network can reach the other region".

**Precision of claims**
- **Describe the mechanism, not a speed.** "Promotes cluster B without waiting for lag to drain", not "promotes cluster B at once".
- **Match the vendor's hedge exactly.** If the docs say "typically within about five minutes", don't write "up to five minutes". If they say a path "should not involve data loss", write "is designed not to lose data", never "no data is lost".
- **Say what the vendor does say before saying what it doesn't.** "Confluent describes the RPO and RTO as low but publishes no figures or SLA for either", not "Confluent publishes no RPO or RTO".
- **Spell out the consequence instead of minimizing it.** "It reprocesses whatever it consumed after the last offset sync, and after an unplanned failover it never sees the records left unmirrored", not "at worst, reprocesses a few records".
- **Label our estimates as ours and say how they move.** "Our working estimate of RPO is…, and that number moves: lag rises with producer throughput and link load."
- **Say what a number covers and what it leaves out.** A failover-call duration isn't an end-to-end RTO. List what else adds time (detection and decision, client rebootstrap and DNS caching, Schema Registry steps, state rebuild).
- **Pilot results are pilot measurements, not production commitments.** Write that next to every measured RTO or RPO.
- **Name the actor and the full scope.** "A single API call that the customer makes". "Every failover, restore and failback", not "every operation". "Both Enterprise clusters", not "both clusters", when the limit applies to one cluster type.
- **Carry vendor operating guidance into the runbook step it applies to.** If the docs tell you to wait one offset sync interval before a planned failover, that wait is a numbered step, not a footnote.
- **Carry vendor support limits into the recommendation they constrain.** If an API doesn't support OAuth in its current release, the credential section says so and says what to use instead.

**Sentences**
- **Never use a citation as a noun.** "as described in [13]" turns into "as described in." when the Word copy strips citations. Name the source in words and keep the marker: "as described in Confluent's Java OAuth client page (section 12) [13]".
- **Join a fact and its contrast in one sentence.** "Each part is documented, but the combination isn't, so an incident on it has no support path." Not two fragments and a "That's why".
- **Cut sentences about the document itself.** "This section is the only place this paper describes…" and "Read these rules as the boundary." add nothing. Delete them.
- **Use "for that reason" or "so", not "That's why", to link a cause to a decision.**

**Never add a claim the review can't source.** A redline once added "The pilot confirms that in practice" with no pilot result behind it. Every added sentence needs a citation, a labeled pilot observation ("In a pilot, …") or a recommendation callout. Re-verify any reviewer-added claim before it ships.

| Before (draft) | After (reviewed) |
|---|---|
| `## 5. The pair moves through four states` | `## 5. Failover states and runbook` |
| `### 5.2 A planned move loses nothing and fails back directly` | `### 5.2 Planned failover` |
| Promotes cluster B at once. | Promotes cluster B without waiting for lag to drain. |
| New topics take up to five minutes to reach cluster B. | A new topic typically takes about five minutes to reach cluster B. |
| …the link runs from B to A, and no data is lost. | …the link runs from B to A. The planned path waits for lag to drain and is designed not to lose data. |
| The RPO is the mirror lag at the outage. | Our working estimate of RPO is the mirror lag at the moment of the outage. That number moves… |
| It isn't a commitment. | It isn't a commitment, and it covers only the failover call. End-to-end RTO also includes… |
| …written into the DR plan. | …written into the DR plan as pilot measurements, not production commitments. |
| Some of them look like they should work, because each part they depend on is documented. That isn't support. | Some look as if they should work because each part is documented on its own, but that doesn't make the combination supported. |
