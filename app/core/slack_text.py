"""How text reaches Slack without being read as Slack's markup. Shared by what posts to Slack from the application (the notices, `app/adapters/outbound/notify/`) and what
posts from a channel (the approval messages, `app/adapters/inbound/channels/slack/`), which may not import each other's side."""


def escape_mrkdwn(text: str) -> str:
    """Slack reads `&`, `<` and `>` in a message as markup: `<!channel>` pings everyone in the channel and `<url|label>` is a link. A message carries text nobody on the
    team wrote (a person's display name, the reason a model gave, the arguments of a call to approve), so its own `<` and `>` must arrive as characters, which is what
    Slack's documented escaping does. The sender's own `*bold*` is not touched."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
