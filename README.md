# MeeFlix Request Bot

A tiny Discord bot + web service that receives title requests from the MeeFlix app,
**tallies how many times each title is requested**, posts each request to your
Discord channel, keeps an **auto-updating all-time top-10**, and adds
`/leaderboard` and `/monthly` slash commands.

It runs as a **single free Render web service** (the web server and the Discord
bot live in one process).

---

## 1. Create the Discord bot

1. Go to <https://discord.com/developers/applications> → **New Application** → name it "MeeFlix Requests".
2. Left menu → **Bot** → **Add Bot** → **Reset Token** → **Copy** the token. Keep it secret — this is `DISCORD_TOKEN`.
3. Still on the Bot page, you do **not** need any privileged intents (we only post messages and use slash commands).
4. Left menu → **OAuth2 → URL Generator**:
   - Scopes: check **`bot`** and **`applications.commands`**
   - Bot Permissions: check **Send Messages** and **Embed Links**
   - Copy the generated URL at the bottom, open it, and **invite the bot to your server**.

## 2. Get your channel ID and server ID

1. In Discord: **User Settings → Advanced → Developer Mode = ON**.
2. Right-click the channel you want requests in → **Copy Channel ID** → that's `DISCORD_CHANNEL_ID`.
3. Right-click your server icon → **Copy Server ID** → that's `GUILD_ID` (optional, but makes slash commands appear instantly).

## 3. Pick a shared secret

Make up any random string (e.g. a password generator value). This is `SHARED_SECRET`.
MeeFlix must send the same value, so only your app can post requests. **Keep it private.**

## 4. Deploy to Render

1. Put these files in a GitHub repo (bot.py, requirements.txt, render.yaml, runtime.txt, README.md).
2. Go to <https://render.com> → **New → Blueprint** → connect the repo. Render reads `render.yaml`.
   (Or **New → Web Service**, point it at the repo, set Build = `pip install -r requirements.txt`,
   Start = `uvicorn bot:app --host 0.0.0.0 --port $PORT`.)
3. In the service's **Environment** tab, add:
   - `DISCORD_TOKEN` = your bot token
   - `DISCORD_CHANNEL_ID` = the channel id
   - `SHARED_SECRET` = your secret
   - `GUILD_ID` = your server id (optional)
   - `DATABASE_URL` = (optional, see step 6)
4. Deploy. When it's live you'll get a URL like `https://meeflix-bot.onrender.com`.
   That base URL is what you paste into MeeFlix (the app adds `/request` itself).

## 5. Keep it awake (important on the free tier)

Render's free web services **sleep after ~15 minutes of no traffic**, which would take
the bot offline. Keep it awake by pinging its health endpoint:

1. Sign up free at <https://uptimerobot.com>.
2. **Add New Monitor** → HTTP(s) → URL = `https://YOUR-APP.onrender.com/health` → check every 5 minutes.

That steady ping keeps the service (and the bot) running 24/7.

## 6. (Recommended) Durable storage

By default the bot stores counts in a local SQLite file. On Render's free tier the
disk is **wiped on every redeploy/restart**, so your tally would reset. To keep counts
permanently:

1. Render → **New → PostgreSQL** (free instance).
2. Copy its **Internal Database URL**.
3. Add it as `DATABASE_URL` in the bot service's Environment, and redeploy.

Now counts persist across restarts. (Note: Render's *free* Postgres expires after ~90 days;
for a long-term setup, either upgrade it or use another free Postgres host like Neon/Supabase
and paste that URL into `DATABASE_URL`.)

## 7. Connect MeeFlix

In MeeFlix: **Settings → Request server (admin)** → paste your Render base URL
(`https://YOUR-APP.onrender.com`) and the same `SHARED_SECRET`. Save — it sends a test
request so you'll see it appear in Discord.

---

## Commands

- **`/leaderboard`** — most-requested titles of all time
- **`/monthly`** — most-requested titles for the current month
- An **auto top-10 message** in the channel updates itself after every request.

## How counting works

Titles are matched case-insensitively with extra spaces ignored, so "Dune", "dune", and
" Dune " all count as the same title. The display name shown is whatever was typed most recently.

## Endpoints (for reference)

- `POST /request` — body `{"title": "...", "profile": "..."}`, header `X-Secret: <SHARED_SECRET>`
- `GET /health` — returns `{"ok": true}` (used by the uptime pinger)
