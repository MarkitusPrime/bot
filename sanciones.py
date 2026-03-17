import discord
from discord.ext import commands, tasks, app_commands
import sqlite3
import re
import time
from datetime import datetime, timedelta
from typing import Optional

# ==================== CONFIGURACIÓN ====================
STAFF_ROLE_ID = 1482759467387850862          # ← Tu ID de rol STAFF (mismo que en tickets)
MUTE_ROLE_ID = 1483048122560151614                             # ← CAMBIA ESTO por el ID del rol "Castigado"
MOD_LOG_CHANNEL_ID = 1483047630958362644                       # ← CAMBIA ESTO por el ID del canal "mod-logs"

# Auto-escalada (puedes cambiar los números)
WARN_THRESHOLDS = {
    3: ("mute", "1h"),
    5: ("ban", "1d"),
    7: ("ban", "permanent")
}
# =======================================================

def parse_duration(duration_str: str) -> Optional[timedelta]:
    """Convierte '1h', '30m', '2d', '1d 12h' en timedelta"""
    if not duration_str or duration_str.lower() in ["permanent", "perm", "∞"]:
        return None
    
    pattern = re.compile(r'(\d+)([dhms])', re.IGNORECASE)
    matches = pattern.findall(duration_str)
    
    if not matches:
        raise ValueError("Formato inválido. Usa: 1h, 30m, 2d, 1d 12h")
    
    total = timedelta()
    for value, unit in matches:
        value = int(value)
        if unit.lower() == 'd':
            total += timedelta(days=value)
        elif unit.lower() == 'h':
            total += timedelta(hours=value)
        elif unit.lower() == 'm':
            total += timedelta(minutes=value)
        elif unit.lower() == 's':
            total += timedelta(seconds=value)
    return total

class SancionesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db = sqlite3.connect("sanciones.db", check_same_thread=False)
        self.cursor = self.db.cursor()
        self.create_tables()
        self.check_expired.start()

    def create_tables(self):
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS infractions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                user_id INTEGER,
                mod_id INTEGER,
                type TEXT,
                reason TEXT,
                duration TEXT,
                issued_at INTEGER,
                expires_at INTEGER,
                active INTEGER DEFAULT 1
            )
        """)
        self.db.commit()

    # ====================== TAREA AUTOMÁTICA ======================
    @tasks.loop(minutes=1)
    async def check_expired(self):
        now = int(time.time())
        self.cursor.execute("SELECT * FROM infractions WHERE active=1 AND expires_at IS NOT NULL AND expires_at <= ?", (now,))
        expired = self.cursor.fetchall()

        for row in expired:
            guild = self.bot.get_guild(row[1])
            if not guild:
                continue
            user_id = row[2]
            inf_type = row[4]

            try:
                if inf_type in ["mute", "tempmute"]:
                    member = guild.get_member(user_id)
                    if member:
                        mute_role = guild.get_role(MUTE_ROLE_ID)
                        if mute_role:
                            await member.remove_roles(mute_role, reason="Mute expirado automáticamente")

                elif inf_type in ["ban", "tempban"]:
                    user = discord.Object(id=user_id)
                    await guild.unban(user, reason="Ban expirado automáticamente")

                # Marcar como inactivo
                self.cursor.execute("UPDATE infractions SET active=0 WHERE id=?", (row[0],))
                self.db.commit()

            except:
                pass  # Si el usuario ya no existe, no pasa nada

    @check_expired.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()

    # ====================== LOGS ======================
    async def send_log(self, guild: discord.Guild, embed: discord.Embed):
        channel = guild.get_channel(MOD_LOG_CHANNEL_ID)
        if channel:
            await channel.send(embed=embed)

    # ====================== CONTAR ADVERTENCIAS ======================
    def count_active_warns(self, guild_id: int, user_id: int) -> int:
        self.cursor.execute("""
            SELECT COUNT(*) FROM infractions 
            WHERE guild_id=? AND user_id=? AND type='warn' AND active=1
        """, (guild_id, user_id))
        return self.cursor.fetchone()[0]

    # ====================== COMANDOS ======================
    @app_commands.command(name="advertir", description="Da una advertencia a un usuario")
    @app_commands.checks.has_role(STAFF_ROLE_ID)  # o usa has_permissions(manage_messages=True)
    async def advertir(self, interaction: discord.Interaction, usuario: discord.Member, razon: str):
        if usuario.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ No puedes sancionar a alguien con rol igual o superior.", ephemeral=True)
            return

        guild_id = interaction.guild.id
        now = int(time.time())

        self.cursor.execute("""
            INSERT INTO infractions (guild_id, user_id, mod_id, type, reason, issued_at, expires_at, active)
            VALUES (?, ?, ?, ?, ?, ?, NULL, 1)
        """, (guild_id, usuario.id, interaction.user.id, "warn", razon, now))
        self.db.commit()

        warns = self.count_active_warns(guild_id, usuario.id)

        embed = discord.Embed(title="⚠️ Advertencia", color=discord.Color.orange())
        embed.add_field(name="Usuario", value=usuario.mention, inline=True)
        embed.add_field(name="Moderador", value=interaction.user.mention, inline=True)
        embed.add_field(name="Razón", value=razon, inline=False)
        embed.add_field(name="Total de advertencias", value=f"**{warns}**", inline=False)
        embed.set_footer(text=f"ID: {usuario.id}")

        await self.send_log(interaction.guild, embed)
        await interaction.response.send_message(f"✅ Advertencia aplicada a {usuario.mention} ({warns} warns totales)", ephemeral=True)

        # AUTO-ESCALADA
        if warns in WARN_THRESHOLDS:
            action, dur = WARN_THRESHOLDS[warns]
            if action == "mute":
                await self._apply_mute(interaction, usuario, dur, f"Auto-escalada por {warns} advertencias")
            elif action == "ban":
                await self._apply_ban(interaction, usuario, dur, f"Auto-escalada por {warns} advertencias")

    @app_commands.command(name="silenciar", description="Silencia temporal o permanentemente")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def silenciar(self, interaction: discord.Interaction, usuario: discord.Member, 
                       duracion: Optional[str] = None, razon: str = "Sin razón especificada"):
        await self._apply_mute(interaction, usuario, duracion, razon)

    async def _apply_mute(self, interaction: discord.Interaction, member: discord.Member, duration: Optional[str], reason: str):
        if MUTE_ROLE_ID == 0:
            await interaction.response.send_message("❌ No has configurado el ID del rol Muted.", ephemeral=True)
            return

        delta = None
        expires = None
        duration_text = "permanente"
        if duration:
            try:
                delta = parse_duration(duration)
                if delta:
                    expires = int(time.time() + delta.total_seconds())
                    duration_text = duration
            except ValueError as e:
                await interaction.response.send_message(f"❌ {e}", ephemeral=True)
                return

        mute_role = interaction.guild.get_role(MUTE_ROLE_ID)
        await member.add_roles(mute_role, reason=reason)

        now = int(time.time())
        self.cursor.execute("""
            INSERT INTO infractions (guild_id, user_id, mod_id, type, reason, duration, issued_at, expires_at, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, (interaction.guild.id, member.id, interaction.user.id, "mute", reason, duration_text, now, expires))
        self.db.commit()

        embed = discord.Embed(title="🔇 Silencio aplicado", color=discord.Color.red())
        embed.add_field(name="Usuario", value=member.mention, inline=True)
        embed.add_field(name="Moderador", value=interaction.user.mention, inline=True)
        embed.add_field(name="Duración", value=duration_text, inline=True)
        embed.add_field(name="Razón", value=reason, inline=False)
        await self.send_log(interaction.guild, embed)

        await interaction.response.send_message(f"✅ {member.mention} ha sido silenciado ({duration_text})", ephemeral=True)

    @app_commands.command(name="banear", description="Banea temporal o permanentemente")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def banear(self, interaction: discord.Interaction, usuario: discord.Member, 
                    duracion: Optional[str] = None, razon: str = "Sin razón especificada"):
        await self._apply_ban(interaction, usuario, duracion, razon)

    async def _apply_ban(self, interaction: discord.Interaction, member: discord.Member, duration: Optional[str], reason: str):
        delta = None
        expires = None
        duration_text = "permanente"
        if duration:
            try:
                delta = parse_duration(duration)
                if delta:
                    expires = int(time.time() + delta.total_seconds())
                    duration_text = duration
            except ValueError as e:
                await interaction.response.send_message(f"❌ {e}", ephemeral=True)
                return

        await interaction.guild.ban(member, reason=reason)

        now = int(time.time())
        self.cursor.execute("""
            INSERT INTO infractions (guild_id, user_id, mod_id, type, reason, duration, issued_at, expires_at, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, (interaction.guild.id, member.id, interaction.user.id, "ban", reason, duration_text, now, expires))
        self.db.commit()

        embed = discord.Embed(title="⛔ Ban aplicado", color=discord.Color.dark_red())
        embed.add_field(name="Usuario", value=member.mention, inline=True)
        embed.add_field(name="Moderador", value=interaction.user.mention, inline=True)
        embed.add_field(name="Duración", value=duration_text, inline=True)
        embed.add_field(name="Razón", value=reason, inline=False)
        await self.send_log(interaction.guild, embed)

        await interaction.response.send_message(f"✅ {member.mention} ha sido baneado ({duration_text})", ephemeral=True)

    @app_commands.command(name="expulsar", description="Expulsa a un usuario del servidor")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def expulsar(self, interaction: discord.Interaction, usuario: discord.Member, razon: str = "Sin razón especificada"):
        await interaction.guild.kick(usuario, reason=razon)

        now = int(time.time())
        self.cursor.execute("""
            INSERT INTO infractions (guild_id, user_id, mod_id, type, reason, issued_at, active)
            VALUES (?, ?, ?, ?, ?, ?, 1)
        """, (interaction.guild.id, usuario.id, interaction.user.id, "kick", razon, now))
        self.db.commit()

        embed = discord.Embed(title="👢 Expulsión", color=discord.Color.gold())
        embed.add_field(name="Usuario", value=usuario.mention, inline=True)
        embed.add_field(name="Moderador", value=interaction.user.mention, inline=True)
        embed.add_field(name="Razón", value=razon, inline=False)
        await self.send_log(interaction.guild, embed)

        await interaction.response.send_message(f"✅ {usuario.mention} ha sido expulsado.", ephemeral=True)

    @app_commands.command(name="desilenciar", description="Quita el silencio a un usuario")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def desilenciar(self, interaction: discord.Interaction, usuario: discord.Member):
        mute_role = interaction.guild.get_role(MUTE_ROLE_ID)
        if mute_role and mute_role in usuario.roles:
            await usuario.remove_roles(mute_role, reason="Desmute manual")
        self.cursor.execute("UPDATE infractions SET active=0 WHERE guild_id=? AND user_id=? AND type='mute' AND active=1", 
                          (interaction.guild.id, usuario.id))
        self.db.commit()

        await interaction.response.send_message(f"✅ {usuario.mention} ha sido desmuteado.", ephemeral=True)

    @app_commands.command(name="desbanear", description="Desbanea a un usuario")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def desbanear(self, interaction: discord.Interaction, usuario_id: str):
        try:
            user = discord.Object(id=int(usuario_id))
            await interaction.guild.unban(user, reason="Desban manual")
            self.cursor.execute("UPDATE infractions SET active=0 WHERE guild_id=? AND user_id=? AND type LIKE '%ban%' AND active=1", 
                              (interaction.guild.id, int(usuario_id)))
            self.db.commit()
            await interaction.response.send_message(f"✅ Usuario con ID `{usuario_id}` desbaneado.", ephemeral=True)
        except:
            await interaction.response.send_message("❌ No se pudo desbanear (ID incorrecto o no está baneado).", ephemeral=True)

    @app_commands.command(name="historial", description="Muestra el historial de sanciones de un usuario")
    @app_commands.checks.has_role(STAFF_ROLE_ID)
    async def historial(self, interaction: discord.Interaction, usuario: discord.Member):
        self.cursor.execute("""
            SELECT type, reason, duration, issued_at, expires_at 
            FROM infractions 
            WHERE guild_id=? AND user_id=? 
            ORDER BY issued_at DESC
        """, (interaction.guild.id, usuario.id))
        rows = self.cursor.fetchall()

        if not rows:
            await interaction.response.send_message(f"✅ {usuario.mention} no tiene sanciones.", ephemeral=True)
            return

        embed = discord.Embed(title=f"📋 Historial de {usuario}", color=discord.Color.blue())
        for row in rows[:10]:  # máximo 10 para no saturar
            tipo = row[0].upper()
            fecha = datetime.fromtimestamp(row[3]).strftime("%d/%m/%Y %H:%M")
            dur = row[2] or "permanente"
            embed.add_field(name=f"{tipo} - {fecha}", value=f"Razón: {row[1]}\nDuración: {dur}", inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(SancionesCog(bot))
    print("→ Cog de Sanciones cargado correctamente")