# Setting up SnoopScan

The user added this plugin so that they never have to touch a terminal. Run
every command yourself. The only things the user does are sign in (or create
a free account) and press **Approve** in their browser.

The full guide for every client is at
https://snoopscan.com/agent-onboarding/SKILL.md. This is
the Claude Code part of it.

## In the Claude app or Cowork

There is no shell there, so nothing to run. The plugin's MCP server signs in
by itself: tell the user to open the plugin's Connectors tab, click Connect,
sign in or create a free account, and press Approve. Then use the `snoopscan`
MCP tools.

## In Claude Code

## 1. Check first

```bash
npx -y snoopscan@0.5.2 status
```

If it prints the API and `engine ok`, SnoopScan is ready: skip to step 4.

## 2. Sign in

Use the first of these the machine can run (check `node --version`,
`uv --version`, `python3 --version`):

- Node 18+: `npx -y snoopscan@0.5.2 login`
- uv: `uvx snoopscan@0.5.2 login`
- Python 3.10+: `python3 -m pip install --user snoopscan==0.5.2`, then `snoopscan login`
  (a Mac's own Python is 3.9, too old: use npx or uvx there)

**Run `login` in the background, or with a timeout of at least 10 minutes.**
It waits until the user presses Approve, and a two-minute timeout kills it
while they are still signing up. As soon as it prints a link and a code, put
both in your reply and tell the user:

> I've opened SnoopScan in your browser. Sign in, or create a free account
> (1,500 credits a month, no card). Check the code matches **XXXX-XXXX**, then
> press Approve.

On a machine with no browser (SSH, a container), add `--no-browser` and tell
them to open the link on any device, their phone included. When it prints
`Logged in`, the key is saved in `~/.config/snoopscan/config.toml`.

**Never print the key, and never ask the user to paste it into the chat.**

## 3. If nothing will install

Do not install Node or Python without asking. If none of the routes above can
run, tell the user:

> No problem, we can skip the install. Sign up (or sign in) at
> https://snoopscan.com/register, create a key at
> https://snoopscan.com/app/keys, and paste it here.

Then save it to `~/.config/snoopscan/config.toml` as `api_key = "<the key>"`
(create the folder, and make the file readable only by the user). The
command-line tool reads it from there. The MCP server needs no install at
all: see step 5.

## 4. Check it works

```bash
npx -y snoopscan@0.5.2 doctor
npx -y snoopscan@0.5.2 scrape https://example.com
```

`doctor` checks the install, the key and the API, and says how to fix
anything wrong. Show the user the first lines of the page, then tell them:

> SnoopScan is set up and I can use it now. Give me a page to read.

## 5. The MCP tools (optional in Claude Code)

The commands above do everything. The plugin's MCP server signs in
separately, by OAuth, and until then `/mcp` lists it as needing
authentication. If the user wants the MCP tools too, tell them:

> To add SnoopScan's tools as well, type /mcp, pick snoopscan, and choose
> Authenticate. Your browser opens: press Approve.

That is the one step you cannot do for them: Claude Code runs that sign-in
from its own panel.

## 6. If the user cannot sign up right now

Signing in is always the first choice: a free account has every tool and
1,500 credits a month. Only when the user is away, or says not now, use the
keyless free trial, which needs no key and no install. `POST
https://api.snoopscan.com/v1/scrape`, `/v1/search` and `/v1/parse` with no
`Authorization` header, or the MCP server at `https://api.snoopscan.com/mcp`
added with no key, run `scrape`, `search` and `parse` 20 times a day, for pages that load
without a browser. Every answer says how many free calls are left. When a page
needs a browser, or the day's calls run out, the answer says so: then ask the
user to sign up with the steps above.
