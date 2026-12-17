# Provider Readiness

Provider setup should feel like business onboarding, not developer config. Start
with the job the operator is trying to do, then use `mb` facts to name what is
ready or missing.

## First Commands

Run from the business repo:

```bash
mb status --json --peek
mb doctor
```

Use `mb status --json --peek` first when the operator asks "what should I do
next?" and "what should I connect?" (it lists the providers that are missing).
Use `mb doctor` when something looks broken. Keys live in the business's
1Password agent vault and reach a command through `op-exec run` (see
docs/connect.md).

## Numbered Choice Pattern

When a provider is missing, give exactly two or three numbered choices:

> "This action needs [business capability].
>
> 1. Set up [provider] now — `[exact command from mb]`
> 2. Skip for this session — [specific limitation]
> 3. Tell me why — `mb educational provider-readiness`"

Do not ask for tokens in prose unless the CLI repair command already says which
provider is missing. Never ask the operator to commit tokens or paste them into
GitHub.

## Decision Tree

1. **GitHub** - durable work threads, proposals, reviews, and shipped history.
   - Use when: issue drafts, PRs, review, release coordination, or team visibility.
   - Check/fix: `mb status --json --peek`, then `gh auth status`.

2. **Cloudflare** - sites, DNS, Pages, and future Workers.
   - Use when: publish a landing page, attach a domain, or deploy a site.
   - Check/fix: `verify_live.py cloudflare` through `op-exec run` (see `/mb-site`).

3. **Google / Workspace** - Drive, Docs, Sheets, Slides, and source material.
   - Use when: a workflow needs existing Google files.
   - Check/fix: `mb status --json --peek`.

4. **Meta Ads** - ad accounts, campaigns, pixels, and future performance facts
   through the official Meta Ads CLI after a read-only `meta auth status`, run
   through `op-exec run`, passes.
   - Use when: paid-ad generation, review, or learning needs account context.
   - Check/fix: `mb status --json --peek`.

5. **Apify** - optional research sidecar for scraping, YouTube, Instagram, and web mining.
   - Use when: research or organic workflows need structured external data.
   - Check/fix: the Apify MCP tools are present (`mcp__apify__*`).

## Support Boundary

Readiness means `mb` can see local metadata and the safest available credential
check has the reported state. It does not mean every future provider workflow is
implemented. Claude Code is still the only supported runtime today.
