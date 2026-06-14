import discord
from discord import app_commands
from discord.ext import commands, tasks
import random
import asyncio
import json
import os

# ==================== KONFIGURASI ====================
TOKEN = os.getenv("DISCORD_TOKEN")
POINTS_FILE = "data/points.json"
CONFIG_FILE = "data/config.json"

os.makedirs("data", exist_ok=True)

# ==================== FUNGSI DATA ====================
def load_json(path, default=None):
    if default is None:
        default = {}
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return default

def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=4)

points_db = load_json(POINTS_FILE)
config_db = load_json(CONFIG_FILE)

def save_all():
    save_json(POINTS_FILE, points_db)
    save_json(CONFIG_FILE, config_db)

# ==================== BOT SETUP ====================
intents = discord.Intents.default()
intents.voice_states = True   # Wajib untuk deteksi member di voice channel
bot = commands.Bot(command_prefix="!", intents=intents)

# ==================== POIN OTOMATIS (10/MENIT) ====================
@tasks.loop(seconds=60)
async def award_points():
    for guild in bot.guilds:
        watch_id = config_db.get(str(guild.id), {}).get("watch_channel")
        if not watch_id:
            continue
        channel = guild.get_channel(int(watch_id))
        if not channel or not isinstance(channel, discord.VoiceChannel):
            continue
        for member in channel.members:
            if member.bot:
                continue
            uid = str(member.id)
            entry = points_db.setdefault(uid, {"points": 0})
            entry["points"] += 10
    save_all()

@bot.event
async def on_ready():
    print(f"✅ {bot.user} online!")
    try:
        synced = await bot.tree.sync()
        print(f"🔁 {len(synced)} perintah tersinkronisasi")
    except Exception as e:
        print(f"Gagal sinkronisasi: {e}")
    award_points.start()

# ==================== PERINTAH ADMIN ====================
@bot.tree.command(name="setwatchchannel")
@app_commands.describe(channel="Voice channel untuk live streaming")
@app_commands.default_permissions(administrator=True)
async def set_watch(interaction: discord.Interaction, channel: discord.VoiceChannel):
    gid = str(interaction.guild.id)
    config_db.setdefault(gid, {})["watch_channel"] = channel.id
    save_all()
    await interaction.response.send_message(
        f"🔴 Channel live diset ke {channel.mention}. Penonton dapat 10 poin/menit.",
        ephemeral=True
    )

# ==================== PERINTAH EKONOMI ====================
@bot.tree.command(name="balance", description="Cek saldo poin kamu atau user lain")
@app_commands.describe(member="User yang ingin dicek (opsional)")
async def balance(interaction: discord.Interaction, member: discord.Member = None):
    target = member or interaction.user
    poin = points_db.get(str(target.id), {}).get("points", 0)
    await interaction.response.send_message(f"💰 **{target.display_name}**: {poin} poin")

@bot.tree.command(name="leaderboard", description="10 orang dengan poin tertinggi")
async def leaderboard(interaction: discord.Interaction):
    sorted_ = sorted(points_db.items(), key=lambda x: x[1].get("points", 0), reverse=True)[:10]
    embed = discord.Embed(title="🏆 Leaderboard Poin", color=0xFFD700)
    for i, (uid, data) in enumerate(sorted_, 1):
        user = bot.get_user(int(uid)) or await bot.fetch_user(int(uid))
        name = user.display_name if user else f"ID {uid}"
        embed.add_field(name=f"{i}. {name}", value=f"{data['points']} poin", inline=False)
    await interaction.response.send_message(embed=embed)

# ==================== GAME: BLACKJACK (TARUHAN) ====================
class BlackjackView(discord.ui.View):
    def __init__(self, player: discord.Member, bet: int):
        super().__init__(timeout=60)
        self.player = player
        self.bet = bet
        self.deck = self._make_deck()
        random.shuffle(self.deck)
        self.player_hand = [self.deck.pop(), self.deck.pop()]
        self.dealer_hand = [self.deck.pop(), self.deck.pop()]
        self.game_over = False

    def _make_deck(self):
        suits = ["♠", "♥", "♦", "♣"]
        ranks = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
        return [f"{r}{s}" for s in suits for r in ranks]

    def _value(self, hand):
        v, a = 0, 0
        for c in hand:
            r = c[:-1]
            if r in "JQK": v += 10
            elif r == "A": a += 1; v += 11
            else: v += int(r)
        while v > 21 and a > 0:
            v -= 10
            a -= 1
        return v

    def _embed(self, hide_dealer=True):
        embed = discord.Embed(title="🃏 Blackjack", color=0x2ECC71)
        embed.add_field(name=f"Kamu (Taruhan {self.bet})",
                        value=f"{', '.join(self.player_hand)} → {self._value(self.player_hand)}",
                        inline=False)
        if hide_dealer:
            embed.add_field(name="Dealer", value=f"🂠, {self.dealer_hand[1]}", inline=False)
        else:
            embed.add_field(name="Dealer", value=f"{', '.join(self.dealer_hand)} → {self._value(self.dealer_hand)}", inline=False)
        return embed

    async def end_game(self, interaction, result):
        self.game_over = True
        for child in self.children:
            child.disabled = True
        uid = str(self.player.id)
        if "menang" in result:
            points_db[uid]["points"] += self.bet * 2   # taruhan kembali + untung
        elif "Seri" in result:
            points_db[uid]["points"] += self.bet       # taruhan dikembalikan
        save_all()
        embed = self._embed(hide_dealer=False)
        embed.add_field(name="Hasil", value=result, inline=False)
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.green)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.player or self.game_over:
            return await interaction.response.defer()
        self.player_hand.append(self.deck.pop())
        if self._value(self.player_hand) > 21:
            await self.end_game(interaction, "💥 Busted! Kamu kalah.")
        elif self._value(self.player_hand) == 21:
            await self.stand(interaction, button)
        else:
            await interaction.response.edit_message(embed=self._embed(), view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.red)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.player or self.game_over:
            return await interaction.response.defer()
        while self._value(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())
        p = self._value(self.player_hand)
        d = self._value(self.dealer_hand)
        if d > 21:       res = "🎉 Dealer busted! Kamu menang."
        elif p > d:      res = "🎉 Kamu menang!"
        elif p < d:      res = "😢 Dealer menang."
        else:            res = "🤝 Seri."
        await self.end_game(interaction, res)

@bot.tree.command(name="blackjack")
@app_commands.describe(bet="Jumlah poin taruhan")
async def blackjack(interaction: discord.Interaction, bet: int):
    uid = str(interaction.user.id)
    saldo = points_db.get(uid, {}).get("points", 0)
    if bet <= 0 or bet > saldo:
        return await interaction.response.send_message("Taruhan tidak valid atau saldo kurang.", ephemeral=True)
    points_db[uid]["points"] -= bet
    save_all()
    view = BlackjackView(interaction.user, bet)
    await interaction.response.send_message(embed=view._embed(), view=view)

# ==================== GAME: MATCH PAIR (MEMORY) ====================
class MatchPairView(discord.ui.View):
    def __init__(self, player: discord.Member):
        super().__init__(timeout=120)
        self.player = player
        self.pairs = ["🍎","🍎","🍊","🍊","🍇","🍇","🍒","🍒",
                      "🍋","🍋","🍉","🍉","🍓","🍓","🍑","🍑"]
        random.shuffle(self.pairs)
        self.state = ["❓"] * 16
        self.matched = set()
        self.selected = []
        self.lock = False
        for i in range(16):
            btn = discord.ui.Button(label="❓", style=discord.ButtonStyle.secondary, row=i//4)
            btn.callback = self.make_callback(i)
            self.add_item(btn)

    def make_callback(self, idx):
        async def callback(interaction: discord.Interaction):
            if interaction.user != self.player or self.lock or idx in self.matched:
                return await interaction.response.defer()
            self.state[idx] = self.pairs[idx]
            self.selected.append(idx)
            self.children[idx].label = self.pairs[idx]
            self.children[idx].style = discord.ButtonStyle.primary
            self.children[idx].disabled = True
            await interaction.response.edit_message(view=self)
            if len(self.selected) == 2:
                self.lock = True
                a, b = self.selected
                if self.pairs[a] == self.pairs[b]:
                    self.matched.update([a, b])
                    self.selected.clear()
                    self.lock = False
                    if len(self.matched) == 16:
                        for c in self.children:
                            c.disabled = True
                        await interaction.edit_original_response(content="🎉 Kamu menyelesaikan memory!", view=self)
                        self.stop()
                else:
                    await asyncio.sleep(0.8)
                    for i in (a, b):
                        self.state[i] = "❓"
                        self.children[i].label = "❓"
                        self.children[i].style = discord.ButtonStyle.secondary
                        self.children[i].disabled = False
                    self.selected.clear()
                    self.lock = False
                    await interaction.edit_original_response(view=self)
        return callback

@bot.tree.command(name="matchpair", description="Main game mencocokkan pasangan emoji (4x4)")
async def matchpair(interaction: discord.Interaction):
    await interaction.response.send_message("🧠 **Memory Match**", view=MatchPairView(interaction.user))

# ==================== GAME: DADU ====================
@bot.tree.command(name="dadu", description="Lempar dadu (default 1d6)")
@app_commands.describe(jumlah="Jumlah dadu (1-20)", sisi="Jumlah sisi (2-100)")
async def dadu(interaction: discord.Interaction, jumlah: int = 1, sisi: int = 6):
    if not 1 <= jumlah <= 20 or not 2 <= sisi <= 100:
        return await interaction.response.send_message("Parameter tidak valid!", ephemeral=True)
    hasil = [random.randint(1, sisi) for _ in range(jumlah)]
    await interaction.response.send_message(f"🎲 {', '.join(map(str, hasil))}\n**Total: {sum(hasil)}**")

# ==================== GAME: BATU KERTAS GUNTING ====================
class RPSView(discord.ui.View):
    def __init__(self, player):
        super().__init__(timeout=30)
        self.player = player
        self.bot_pick = random.choice(["🪨", "📄", "✂️"])

    async def resolve(self, interaction, player_choice):
        if interaction.user != self.player:
            return await interaction.response.send_message("Bukan giliranmu!", ephemeral=True)
        b = self.bot_pick
        if player_choice == b: hasil = "🤝 Seri"
        elif (player_choice == "🪨" and b == "✂️") or (player_choice == "📄" and b == "🪨") or (player_choice == "✂️" and b == "📄"):
            hasil = "🎉 Kamu menang"
        else: hasil = "🤖 Bot menang"
        for c in self.children: c.disabled = True
        emb = discord.Embed(title="Batu Kertas Gunting", color=0x9B59B6)
        emb.add_field(name="Kamu", value=player_choice)
        emb.add_field(name="Bot", value=b)
        emb.add_field(name="Hasil", value=hasil, inline=False)
        await interaction.response.edit_message(embed=emb, view=self)
        self.stop()

    @discord.ui.button(label="🪨 Batu", style=discord.ButtonStyle.gray)
    async def batu(self, i, b): await self.resolve(i, "🪨")
    @discord.ui.button(label="📄 Kertas", style=discord.ButtonStyle.gray)
    async def kertas(self, i, b): await self.resolve(i, "📄")
    @discord.ui.button(label="✂️ Gunting", style=discord.ButtonStyle.gray)
    async def gunting(self, i, b): await self.resolve(i, "✂️")

@bot.tree.command(name="rps", description="Main Batu Kertas Gunting melawan bot")
async def rps(interaction: discord.Interaction):
    await interaction.response.send_message("Pilih:", view=RPSView(interaction.user))

# ==================== GAME: COINFLIP ====================
@bot.tree.command(name="coinflip", description="Lempar koin (gambar/angka)")
async def coinflip(interaction: discord.Interaction):
    hasil = random.choice(["🪙 **Gambar**", "🪙 **Angka**"])
    await interaction.response.send_message(hasil)

# ==================== JALANKAN BOT ====================
if __name__ == "__main__":
    if TOKEN is None:
        print("ERROR: DISCORD_TOKEN tidak diset di environment variable!")
    else:
        bot.run(TOKEN)
