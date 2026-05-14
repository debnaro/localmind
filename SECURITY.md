# Security

LocalMind is designed for local-first use.

## Do Not Commit

- `.env`
- API tokens
- MCP bearer tokens
- Telegram bot tokens
- Obsidian vault contents
- database dumps
- generated reports containing private notes

## Recommended Defaults

- Bind REST and MCP services to `127.0.0.1`.
- Use long random tokens for `LOCALMIND_API_TOKEN` and `MCP_CLIENT_TOKENS_JSON`.
- Do not expose LocalMind directly to the public internet.
- If remote access is needed, use SSH tunnels, VPN, or a reverse proxy with strong authentication.

## Reporting Issues

If you find a security issue, open a private advisory or contact the maintainer privately instead of filing a public issue with exploit details.
