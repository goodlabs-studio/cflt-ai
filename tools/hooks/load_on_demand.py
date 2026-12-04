#!/usr/bin/env python3
"""UserPromptSubmit hook: tell Claude which on-demand skills and MCP tools this prompt needs.

The doc workflow, competitive notes and the docs MCP servers are kept out of the always-loaded
context. This hook reads the submitted prompt and, only when it matches, injects a short
instruction to load the right skill or deferred MCP tools before answering. A prompt that
matches nothing gets no output, so the hook costs nothing on unrelated turns.

Wired in .claude/settings.json under hooks.UserPromptSubmit. Test by hand:
  echo '{"prompt":"write a runbook for kafka"}' | python3 -I tools/hooks/load_on_demand.py
"""
import json
import re
import sys

FLAGS = re.IGNORECASE

# Each rule: (name, pattern, instruction). Keep patterns specific: a false positive costs a few
# tokens and a skipped load costs a rule, so lean toward matching, but don't fire on every turn.
RULES = [
    (
        "doc-output",
        re.compile(
            r"\b(runbooks?|tutorials?|quick ?starts?|white ?papers?|reference architectures?"
            r"|write-?ups?|proposals?|decks?|slides?|docx|word doc(ument)?s?|md2docx)\b"
            r"|\b(write|draft|create|make|build|produce|update|revise|rewrite|convert)\b.{0,60}"
            r"\b(docs?|documents?|documentation|guides?)\b",
            FLAGS,
        ),
        "If this request asks you to produce, edit or convert a document (doc, runbook, "
        "tutorial, quickstart, reference architecture, white paper, proposal, deck, slides or "
        "Word), load the `doc-output` skill with the Skill tool before writing anything, and "
        "follow it. Skip this if the request only reads or asks about existing docs.",
    ),
    (
        "competitive-positioning",
        re.compile(r"\b(redpanda|msk|pulsar|warpstream|competit\w*|positioning)\b", FLAGS),
        "If this request compares Confluent with another streaming platform or asks for vendor "
        "positioning, load the `competitive-positioning` skill with the Skill tool first.",
    ),
    (
        "confluent-docs",
        re.compile(
            r"\b(confluent|kafka|flink|ksql\w*|schema registry|schema linking|cluster ?link\w*"
            r"|mirror ?maker|replicator|kraft|cfk|cp-ansible|usm|unified stream manager"
            r"|connectors?|tableflow|privatelink|private link)\b",
            FLAGS,
        ),
        "This looks like a Confluent question. Where current docs matter (configs, API or CLI "
        "syntax, versions, Cloud UI flows, support matrices), load the deferred tools with "
        "ToolSearch query `select:mcp__confluent-docs__list_doc_sources,"
        "mcp__confluent-docs__fetch_docs` and check the docs before answering, per CLAUDE.md "
        "Confluent Canon section 1.",
    ),
    (
        "shadowtraffic-docs",
        re.compile(r"\bshadow ?traffic\b", FLAGS),
        "This is a ShadowTraffic question. Load the deferred tools with ToolSearch query "
        "`select:mcp__shadowtraffic-docs__list_doc_sources,mcp__shadowtraffic-docs__fetch_docs` "
        "and use them before answering. If they aren't available, tell the user to enable "
        "`shadowtraffic-docs` with /mcp instead of answering from training data.",
    ),
]


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    prompt = payload.get("prompt") or ""
    # Slash commands carry their own instructions; don't add to them.
    if not isinstance(prompt, str) or not prompt.strip() or prompt.lstrip().startswith("/"):
        return 0

    hits = [(name, text) for name, rx, text in RULES if rx.search(prompt)]
    if not hits:
        return 0

    context = "On-demand loading (cflt-ai hook):\n" + "\n".join(f"- {text}" for _, text in hits)
    json.dump(
        {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}},
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
