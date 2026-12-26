# discord-bot-general

Bot modular de Discord para administrar un servidor completo.

**Principio central:** todo lo esencial (permisos, moderación, roles,
comandos, registros, recordatorios, cuotas) es lógica determinista en
código y funciona **sin IA**. La IA es un módulo opcional e
intercambiable —Ollama local, LM Studio u otra API OpenAI-compatible—
que solo genera texto y jamás ejecuta acciones. Si la IA se cae, el bot
degrada a respuestas locales (FAQ y resumen extractivo) en vez de romperse.

El diseño completo, sus decisiones y sus límites están en
[ARCHITECTURE.md](ARCHITECTURE.md). Este README es la guía práctica.

---

## Instalación rápida

Requisitos: Python ≥ 3.11.

```bash
git clone <tu-repo> discord-bot-general
cd discord-bot-general
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install .
cp config.example.toml config.toml
cp .env.example .env             # cargá DISCORD_TOKEN acá (gitignored)
python -m bot --doctor           # valida config/BD/módulos sin conectar
python -m bot                    # arranca (lee ./.env si existe)
```

**En Render:** ver [docs/RENDER.md](docs/RENDER.md) (Blueprint con
`render.yaml`: Background Worker 24/7 + disco persistente + env vars;
la IA ahí solo puede ser un proveedor remoto, no tu Ollama local).

Sin Docker también vale; con Docker:

```bash
docker build -t discord-bot-general .
docker run --env-file .env -v botdata:/app/data \
  -v "$PWD/config.toml:/app/config.toml:ro" discord-bot-general
```

### 1) Crear la aplicación en Discord

1. En el [Portal de desarrolladores](https://discord.com/developers/applications)
   → **New Application** → sección **Bot** → *Reset Token* (guardalo en `.env`).
2. En **Bot → Privileged Gateway Intents**, activá:
   - **SERVER MEMBERS INTENT** (saber quién entra/sale y sus roles)
   - **MESSAGE CONTENT INTENT** (imprescindible para leer comandos por prefijo)
3. Invitación: OAuth2 → URL Generator, scopes `bot`
   (y `applications.commands` (los slash commands vienen activados por defecto en el ejemplo),
   permisos de bot sugeridos: *View Channel, Send Messages, Read Message
   History, Manage Messages, Kick Members, Ban Members, Moderate Members,
   Manage Roles, Manage Guild, Embed Links*. **No le des Administrator**:
   el bot verifica jerarquía en código en dos capas.
4. Ubicá el rol del bot por encima de los roles que debe moderar/asignar.

### 2) Verificar antes de invitarlo a producción

```bash
python -m bot --doctor     # config, BD, módulos, proveedores de IA
python -m unittest discover -s tests -v   # 60+ tests, sin red ni token
```

## Comandos

Prefijo por defecto `!` (cambiable global en `config.toml` o por servidor
con `!set prefix ?`). También podés mencionar al bot: `@Bot ping`.

**Slash commands:** con `slash_commands = true` (default en el ejemplo) los
comandos principales existen también como `/ping`, `/help`, `/warn`, `/iam`,
`/ticket`, `/rrole_add`, etc. (35 en total), ejecutados por los *mismos*
handlers y verificaciones que el prefijo. Se sincronizan por servidor al
arrancar; requieren el scope `applications.commands` en la invitación.

| Comando | Qué hace | Permiso |
|---|---|---|
| `!ping` | Estado rápido / tiempo activo | — |
| `!help` / `!help <cmd>` | Comandos visibles / detalle | — |
| `!status` | Uptime, IA, proveedores, BD | — |
| `!config`, `!set`, `!unset` | Configuración del servidor (validada) | Manage Guild |
| `!warn @u [motivo]`, `!warnings @u`, `!clearwarn @u` | Advertencias persistentes | Moderate |
| `!kick`, `!ban`, `!unban`, `!timeout @u 10m` | Moderación clásica | según acción |
| `!clear <n>` | Borra mensajes recientes | Manage Messages |
| `!roles`, `!iam <rol>`, `!uniam <rol>` | Roles auto-asignables (lista blanca) | — |
| `!rrole add <msg_id> <emoji> <rol>`, `!rroles` | Roles por reacción (persistidos) | Manage Roles (set) |
| `!ticket [tema]`, `!ticket close`, `!tickets` | Tickets con canal privado persistido | staff lista/cierra ajenos |
| `!userinfo`, `!serverinfo`, `!roll 2d6` | Información y dados | — |
| `!poll pregunta \| a \| b`, `!vote n`, `!pollclose` | Encuestas por voto | cierre: autor/moderación |
| `!remind 10m texto`, `!reminders` | Recordatorios que sobreviven reinicios | — |
| `!chat <texto>`, `!summarize`, `!explain` | IA (si está activada); resumí respondiendo a un mensaje | — |
| Mencionar al bot | Responde vía IA (o su fallback determinista) | — |

Con la IA apagada, `!chat`/menciones responden un aviso claro y **todos
los demás comandos siguen funcionando igual**.

### Configuración por servidor (`!set`)

Requieren *Manage Guild*. Claves (ver `!config` para la lista viva):
`welcome_channel_id`, `welcome_message` (`{user}`, `{server}`),
`goodbye_message`, `log_channel_id`, `prefix`, `self_roles` (IDs por coma),
`autorole_id`, `banned_words`, `automod_enabled`, `automod_action`
(`delete_warn`|`delete`|`warn`), `ai_channel_id` (canal donde responde sin
mención). Todo valor se valida por tipo antes de guardarse en SQLite.

## IA opcional (apagada por defecto)

En `config.toml`:

```toml
[ai]
enabled = true
overall_timeout_seconds = 60

# 1) Ollama local
[[ai.providers]]
name = "ollama-local"
type = "ollama"
base_url = "http://127.0.0.1:11434"
model = "llama3.2:3b"
timeout_seconds = 60
tier = "small"        # tiny|small|medium|large: adapta tokens/salida

# 2) LM Studio (OpenAI-compatible)
# [[ai.providers]]
# type = "openai-compat"
# base_url = "http://127.0.0.1:1234/v1"
# model = "local-model"
# timeout_seconds = 60

# 3) Remota con clave por entorno (nunca en el TOML)
# [[ai.providers]]
# type = "openai-compat"
# base_url = "https://api.openai.com/v1"
# model = "gpt-4o-mini"
# api_key_env = "OPENAI_API_KEY"
```

Cómo se comporta:

- Los proveedores se intentan **en orden**, con reintentos solo ante
  429/5xx/red, *circuit-breaker* por proveedor y un plazo global.
- Cada modelo recibe un prompt **presupuestado para su capacidad**
  (contexto y salida máx. declarados o descubiertos): un modelo tiny
  recibe historial corto y `max_tokens` duro; uno grande, más contexto.
  Ver ARCHITECTURE.md §4.
- Cuotas diarias de tokens por usuario/servidor y cooldown por usuario,
  aplicadas en código **antes** de llamar al modelo.
- La salida del modelo se sanea (sin `@everyone`, sin falsos comandos,
  recortada al límite) y supera el límite de 2000 de Discord troceada.
- Si todo falla: saludo/FAQ o **resumen extractivo local** para
  `summarize`/`explain`, más aviso de estado. Nunca un traceback al canal.
- `python -m bot --doctor` prueba la salud de los proveedores (timeout
  corto) sin conectar a Discord.

## Estructura

```
bot/
  app.py               arranque, --doctor, carga de .env
  config.py            TOML + entorno, validación, secretos redactados
  context.py           cableado (BD, IA, router, hooks)
  core/                núcleo determinista (sin discord.py)
    engine.py          flujo: automod → comandos → IA
    router.py          comandos por prefijo/mención, permisos, cooldowns
    classifier.py      normalización, intención, idioma, entidades
    chunking.py        troceo Discord 2000 e entrada por tokens
    formatting.py      saneamiento de salidas, duraciones
    permissions.py     chequeos de permiso/jerarquía en código
    settings_schema.py lista blanca de config por servidor
  ai/                  IA intercambiable
    provider.py        interfaz + capacidades por modelo
    providers.py       Ollama, OpenAI-compatible, Mock, Null
    chain.py           fallback + reintentos + circuit-breaker
    budget.py          presupuesto entrada/salida por capacidad
    prompts.py         plantillas cortas por nivel
    service.py         cuotas, historial podado, fallbacks locales
  storage/             SQLite (settings, warnings, reminders, uso, auditoría)
  modules/             core_admin, moderation, roles, utility,
                       welcome, audit, ai_chat, tickets (activables)
  discord_adapter/     único paquete que importa discord.py
tests/                 unittest offline (fakes en memoria)
```

Agregar una funcionalidad = un módulo nuevo registrado en
`bot/modules/__init__.py` + su nombre en `modules` de `config.toml`.
Sin tocar el núcleo. Detalle en ARCHITECTURE.md §9.

## Operación

- **Datos:** un SQLite en `data/bot.db` (WAL, esquema v2 con migración automática desde v1). Backup = copiar el archivo
  (con el bot detenido o usando `sqlite3 .backup`).
- **Logs:** stderr con niveles (`log_level` en config). Las acciones de
  moderación y los cambios de config quedan además en `audit_log`.
- **Actualizar:** `git pull && pip install .` y reiniciar.
- **Tests:** `python -m unittest discover -s tests -v` (no instala nada:
  stdlib pura; `pip install .` solo hace falta para correr el bot).
- **CI:** `.github/workflows/tests.yml` corre tests + doctor + import del
  adaptador contra discord.py real en Python 3.11/3.12.

## Seguridad (resumen)

Token y claves solo por entorno/`.env` (gitignoreado) y redactados en
logs. SQL siempre parametrizado. Permisos y jerarquía verificados en el
núcleo **y** otra vez en el adaptador antes de ejecutar una acción. La
IA no tiene herramientas ni puede disparar comandos: su texto pasa por
saneamiento obligatorio. Detalle en ARCHITECTURE.md §5.

## Estado y roadmap

v1: núcleo determinista completo + IA opcional con fallback en cadena.
**Etapa 2 (completada):** slash commands completos (35) sobre el mismo
router, roles por reacción persistidos, tickets con canales persistidos y
encuestas persistentes. Etapa 3: *streaming* opcional por proveedor y
panel web mínimo de estado/auditoría. Postgres/sharding quedan fuera a
propósito hasta que la escala lo pida. Ver ARCHITECTURE.md §10.
