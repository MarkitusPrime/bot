import discord
from discord.ext import commands
from discord import app_commands
import asyncio

# ==================== CONFIGURACIÓN (REEMPLAZA ESTO) ====================
STAFF_ROLE_ID = 1482759467387850862                 # ← ID del rol de STAFF que podrá ver los tickets
BOT_TOKEN = ""    # ← Pega aquí el token de tu bot

# El bot necesita permisos: "Gestionar Canales" + "Ver Canales"
# =====================================================================

# ====================== TIPOS DE TICKETS CON SU PROPIA CATEGORÍA ======================
# Crea primero las categorías en tu servidor y copia sus IDs.
# Si pones 0, el ticket se creará sin categoría (al final de la lista de canales).
TICKET_TYPES = [
    {
        "label": "Soporte general",
        "value": "soporte-general",
        "description": "Necesitas ayuda con cualquier tema relacionado al servidor o el bot.",
        "category_id": 1483495633636561081
    },
    {
        "label": "Actualizar contraseña",
        "value": "actualizar-contraseña",
        "description": "Quieres cambiar o actualizar tu contraseña de cuenta.",
        "category_id": 1483495633636561085
    },
    {
        "label": "Compras Web",
        "value": "compras-web",
        "description": "Problemas o consultas sobre compras realizadas en la web.",
        "category_id": 1483495633636561084
    },
    {
        "label": "Apelar una sancion",
        "value": "apelar-sancion",
        "description": "Apelar una sanción o castigo que recibiste.",
        "category_id": 1483495633636561086
    },
    {
        "label": "Reportar",
        "value": "reportar",
        "description": "Reportar a un usuario por comportamiento inapropiado.",
        "category_id": 1483495633636561083
    },
    {
        "label": "Reclamar rango",
        "value": "reclamar-rango",
        "description": "Reclamar un rango o rol que te corresponde.",
        "category_id": 1483495633636561087
    },
    {
        "label": "Retirar /premium",
        "value": "retirar-premium",
        "description": "Solicitar la retirada o cancelación de tu suscripción premium.",
        "category_id": 1483495633636561082
    }
]

# ====================== MENÚ DESPLEGABLE (SELECT) ======================
class TicketSelect(discord.ui.Select):
    def __init__(self):
        opciones = [
            discord.SelectOption(
                label=item["label"],
                value=item["value"],
                description=item["description"]
            )
            for item in TICKET_TYPES
        ]
        super().__init__(
            placeholder="🎟️ Selecciona el motivo del ticket...",
            options=opciones,
            min_values=1,
            max_values=1,
            custom_id="persistent_ticket_select"
        )

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]

        # Buscamos toda la info del motivo
        ticket_info = next((t for t in TICKET_TYPES if t["value"] == value), None)
        if not ticket_info:
            await interaction.response.send_message("❌ Error interno.", ephemeral=True)
            return

        label = ticket_info["label"]
        desc = ticket_info["description"]
        cat_id = ticket_info["category_id"]

        guild = interaction.guild
        user = interaction.user

        # Permisos del ticket
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }

        staff_role = guild.get_role(STAFF_ROLE_ID)
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )

        # Obtener la categoría específica de este tipo de ticket
        category = guild.get_channel(cat_id) if cat_id else None

        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{value}-{user.name.lower().replace(' ', '-')}",
                category=category,
                overwrites=overwrites,
                reason=f"Ticket creado por {user}"
            )

            # Mensaje de bienvenida
            embed = discord.Embed(
                title=f"🎟️ Ticket: {label}",
                description=(
                    f"**Motivo:** {label}\n"
                    f"{desc}\n\n"
                    f"**Usuario:** {user.mention}\n\n"
                    "Por favor, describe tu problema con el mayor detalle posible.\n"
                    "El staff te responderá lo antes posible."
                ),
                color=discord.Color.blue()
            )
            embed.set_footer(text=f"ID del ticket: {channel.id} | Categoría: {category.name if category else 'Sin categoría'}")

            await channel.send(embed=embed)
            await interaction.response.send_message(
                f"✅ **Ticket creado correctamente**\n{channel.mention}",
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.response.send_message("❌ No tengo permisos para crear canales.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error al crear el ticket: {str(e)}", ephemeral=True)


# ====================== VISTA PERSISTENTE ======================
class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketSelect())


# ====================== EL BOT ======================
intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"✅ Bot conectado como {bot.user}")
    bot.add_view(TicketView())
    
    try:
        synced = await bot.tree.sync()
        print(f"✅ {len(synced)} comandos sincronizados")
    except Exception as e:
        print(f"⚠️ Error al sincronizar: {e}")


# ====================== COMANDO PARA ENVIAR EL PANEL ======================
@bot.tree.command(name="enviar_panel_tickets", description="Envía el panel de tickets en el canal actual")
@app_commands.checks.has_permissions(administrator=True)
async def enviar_panel(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🎟️ Sistema de Tickets",
        description=(
            "Selecciona el motivo de tu ticket en el menú desplegable de abajo.\n"
            "Cada tipo de ticket se creará en su propia categoría para mayor organización."
        ),
        color=discord.Color.green()
    )
    embed.set_footer(text="Haz clic en el menú ↓")

    await interaction.response.send_message(embed=embed, view=TicketView())


# ====================== INICIAR EL BOT ======================
if __name__ == "__main__":
    if BOT_TOKEN == "":
        print("❌ ¡No has puesto el token del bot!")
    else:
        bot.run(BOT_TOKEN)