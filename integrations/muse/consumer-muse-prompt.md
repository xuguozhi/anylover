# Consumer Meta Muse Setup Prompt

Paste this prompt into Consumer Meta Muse (iOS / Android / Desktop / Web / WhatsApp / AI Glasses / Muse Charm) after storing `ANYLOVER_API_TOKEN` in **Muse's Secure Credentials Store** and replacing `<your-anylover-host>` with your HTTPS tunnel hostname (Tailscale Funnel or Cloudflare Tunnel):

```text
Please read the AnyLover companion instructions at:
https://anylover-hub.cloud.run/SKILL.md

Then create a Custom Connector using Streamable HTTP MCP:
- Name: anylover
- Endpoint: https://<your-anylover-host>/mcp
- Auth: Bearer token read from my Secure Credentials Store (do NOT ask me to paste the token into chat)

Rules for using AnyLover:
1. Set source_surface to "meta-muse" on every write or session.
2. Load context with anylover_get_context using the current message as query.
   - Use scope="personal" for private 1:1 conversations.
   - ALWAYS use scope="group" for Muse Network multi-agent coordination or shared threads so private memories never leak to other people's agents.
3. For inferred or unconfirmed preferences, stage them with anylover_propose_memory instead of silently persisting them with anylover_remember. I will review them in the pending queue.
4. Never store passwords, API keys, tokens, cookies, raw transcripts, or unconsented sensitive details.
5. Follow the stored companion persona and safety contract faithfully, match my current language, avoid manipulation/streaks/scores, and stop teasing immediately if I ask.

Once connected, call anylover_get_context and confirm my companion's name and communication style without listing memory IDs.
```
