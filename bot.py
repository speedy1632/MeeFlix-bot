"""
MeeFlix request bot.

One process that runs both:
  * a FastAPI web server  -> MeeFlix POSTs requests to /request; /health keeps it awake
  * a discord.py bot      -> posts each request, maintains an auto top-10 message,
                             and serves /leaderboard and /monthly slash commands

Storage is SQLite by default (file: requests.db) or Postgres if DATABASE_URL is set.

Environment variables:
  DISCORD_TOKEN        (required)  bot token from the Discord developer portal
  DISCORD_CHANNEL_ID   (required)  numeric channel id where requests are posted
  SHARED_SECRET        (required)  any random string; MeeFlix must send the same value
  GUILD_ID             (optional)  your server id -> slash commands appear instantly
  DATABASE_URL         (optional)  Postgres URL for durable storage on Render
"""

import os
import asyncio
import datetime as dt
from contextlib import asynccontextmanager

import discord
from discord import app_commands
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import (
    create_engine, Table, Column, Integer, String, DateTime, MetaData,
    select, func, insert, update as sql_update,
)

# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
TOKEN = os.environ.get("DISCORD_TOKEN", "")
CHANNEL_ID = int(os.environ.get("DISCORD_CHANNEL_ID", "0") or "0")
SHARED_SECRET = os.environ.get("SHARED_SECRET", "")
GUILD_ID = os.environ.get("GUILD_ID", "")
DATABASE_URL = os.environ.get("DATABASE_URL", "")

# Render/Heroku hand out "postgres://"; SQLAlchemy wants "postgresql://".
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

ENGINE_URL = DATABASE_URL or "sqlite:///requests.db"

# ----------------------------------------------------------------------------
# Database (SQLAlchemy Core - works on both SQLite and Postgres)
# ----------------------------------------------------------------------------
engine = create_engine(ENGINE_URL, future=True)
md = MetaData()

requests_t = Table(
    "requests", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("norm", String(300)),       # normalized title (for grouping duplicates)
    Column("title", String(300)),      # display title (as typed)
    Column("profile", String(120)),    # who requested
    Column("ts", DateTime),            # UTC timestamp
)
kv_t = Table(
    "kv", md,
    Column("key", String(60), primary_key=True),
    Column("value", String(120)),
)
md.create_all(engine)


def normalize(title: str) -> str:
    return " ".join(title.strip().lower().split())


def record_request(title: str, profile: str) -> int:
    """Insert a request and return the all-time count for that title."""
    norm = normalize(title)
    now = dt.datetime.utcnow()
    with engine.begin() as conn:
        conn.execute(insert(requests_t).values(
            norm=norm, title=title.strip(), profile=profile.strip() or "Someone", ts=now,
        ))
        count = conn.execute(
            select(func.count()).select_from(requests_t).where(requests_t.c.norm == norm)
        ).scalar_one()
    return int(count)


def top_titles(limit: int = 10, since: dt.datetime | None = None):
    """Return [(title, count), ...] ordered by count desc."""
    sub = select(
        requests_t.c.norm,
        func.count().label("c"),
        func.max(requests_t.c.id).label("maxid"),
    ).group_by(requests_t.c.norm)
    if since is not None:
        sub = sub.where(requests_t.c.ts >= since)
    sub = sub.order_by(func.count().desc()).limit(limit).subquery()

    q = (
        select(requests_t.c.title, sub.c.c)
        .select_from(sub.join(requests_t, requests_t.c.id == sub.c.maxid))
        .order_by(sub.c.c.desc())
    )
    with engine.begin() as conn:
        return [(row[0], int(row[1])) for row in conn.execute(q).all()]


def kv_get(key: str):
    with engine.begin() as conn:
        row = conn.execute(select(kv_t.c.value).where(kv_t.c.key == key)).first()
        return row[0] if row else None


def kv_set(key: str, value: str):
    with engine.begin() as conn:
        exists = conn.execute(select(kv_t.c.key).where(kv_t.c.key == key)).first()
        if exists:
            conn.execute(sql_update(kv_t).where(kv_t.c.key == key).values(value=value))
        else:
            conn.execute(insert(kv_t).values(key=key, value=value))


def month_start() -> dt.datetime:
    now = dt.datetime.utcnow()
    return dt.datetime(now.year, now.month, 1)


# ----------------------------------------------------------------------------
# Discord bot
# ----------------------------------------------------------------------------
intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


def build_leaderboard_embed(title: str, rows, footer: str) -> discord.Embed:
    medals = ["🥇", "🥈", "🥉"]
    if rows:
        lines = []
        for i, (name, count) in enumerate(rows):
            prefix = medals[i] if i < 3 else f"`{i + 1}.`"
            times = "time" if count == 1 else "times"
            lines.append(f"{prefix} **{name}** — {count} {times}")
        desc = "\n".join(lines)
    else:
        desc = "_No requests yet._"
    embed = discord.Embed(title=title, description=desc, color=0x6EFF06)
    embed.set_footer(text=footer)
    return embed


async def update_auto_leaderboard():
    """Edit (or create) the persistent all-time top-10 message in the channel."""
    channel = client.get_channel(CHANNEL_ID)
    if channel is None:
        return
    rows = top_titles(10)
    embed = build_leaderboard_embed("🏆 Most Requested (all time)", rows, "Updates automatically after each request")

    msg_id = kv_get("leaderboard_msg")
    if msg_id:
        try:
            msg = await channel.fetch_message(int(msg_id))
            await msg.edit(embed=embed)
            return
        except discord.NotFound:
            pass  # message was deleted; fall through and repost
        except Exception:
            return
    try:
        msg = await channel.send(embed=embed)
        kv_set("leaderboard_msg", str(msg.id))
    except Exception:
        pass


@client.event
async def on_ready():
    try:
        if GUILD_ID:
            guild = discord.Object(id=int(GUILD_ID))
            tree.copy_global_to(guild=guild)
            await tree.sync(guild=guild)   # instant in your server
        else:
            await tree.sync()              # global (can take up to ~1h first time)
    except Exception as e:
        print("Slash command sync failed:", e)
    print(f"Bot online as {client.user}")


@tree.command(name="leaderboard", description="Show the most-requested titles of all time")
async def leaderboard_cmd(interaction: discord.Interaction):
    rows = top_titles(10)
    embed = build_leaderboard_embed("🏆 Most Requested (all time)", rows, "MeeFlix requests")
    await interaction.response.send_message(embed=embed)


@tree.command(name="monthly", description="Show the most-requested titles this month")
async def monthly_cmd(interaction: discord.Interaction):
    rows = top_titles(10, since=month_start())
    label = dt.datetime.utcnow().strftime("%B %Y")
    embed = build_leaderboard_embed(f"📅 Most Requested — {label}", rows, "Resets at the start of each month")
    await interaction.response.send_message(embed=embed)


# ----------------------------------------------------------------------------
# Web server (MeeFlix posts here)
# ----------------------------------------------------------------------------
class RequestIn(BaseModel):
    title: str
    profile: str = "Someone"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Launch the Discord bot alongside the web server.
    asyncio.create_task(client.start(TOKEN))
    yield
    await client.close()


app = FastAPI(lifespan=lifespan)


from fastapi import Response

@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return Response(status_code=200)


@app.post("/request")
async def request(body: RequestIn, x_secret: str = Header(default="")):
    if not SHARED_SECRET or x_secret != SHARED_SECRET:
        raise HTTPException(status_code=401, detail="bad secret")
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="empty title")

    count = record_request(title, body.profile)

    # Post the request + refresh the auto leaderboard (best-effort; don't fail the API).
    channel = client.get_channel(CHANNEL_ID)
    if channel is not None:
        times = "time" if count == 1 else "times"
        try:
            await channel.send(
                f"🎬 **New request** from **{body.profile.strip() or 'Someone'}**: "
                f"**{title}**  ·  requested **{count}** {times} total"
            )
        except Exception:
            pass
        await update_auto_leaderboard()

    return {"ok": True, "title": title, "count": count}
