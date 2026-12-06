# Reporting a security vulnerability

If you find a security issue in Claude Code Monitor, open the [GitHub security advisories page](https://github.com/lilabrooks/claude-code-monitor/security/advisories) and select **Report a vulnerability**. This sends the details confidentially to the maintainer.

If the button is unavailable, [open an issue](https://github.com/lilabrooks/claude-code-monitor/issues/new) with just the question “How can I send you a confidential security report?” Save the details and any attachments for the confidential channel.

## What to include

- The affected version or commit and your operating system.
- The smallest command or set of steps that reproduces the issue. For a classifier issue, include the classifier mode and relevant flags.
- What you expected, what happened, and the impact. For example, if a project filter includes another project’s prompts, identify which synthetic records crossed that boundary.

Use the [synthetic orchard demo](examples/demo/projects/orchard/) or a small invented transcript to illustrate the problem. A generated dashboard embeds request text even when filters hide it, and a cost report can contain negotiated rates. Keep real transcripts, company reports, credentials, and private rates out of attachments and screenshots. See [Network traffic and data handling](docs/network.md) for the fields each classifier can receive.
