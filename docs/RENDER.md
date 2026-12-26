# Despliegue en Render

Guía para correr **discord-bot-general** en [Render](https://render.com).
Hay dos caminos; el recomendado es el primero.

| | Background Worker (recomendado) | Web Service |
|---|---|---|
| Tipo de proceso | correcto: websocket 24/7 sin puerto | funciona, pero pensado para HTTP |
| Puerto / health check | no necesita | el bot levanta `GET /health` si existe `$PORT` |
| Plan gratuito | no aplica para workers 24/7 (ver planes vigentes) | existe, pero **duerme tras inactividad: el bot se desconecta** |
| Disco persistente | sí, en planes pagos compatibles | sí, en planes pagos compatibles |

> **Regla de oro:** un bot que debe estar siempre en línea va como
> **Background Worker**. El Web Service sirve para probar con plan pago
> o aceptando que se duerma.

## Antes de desplegar (una sola vez, en Discord)

1. Creá la aplicación en el [portal de desarrolladores](https://discord.com/developers/applications) → **Bot → Reset Token** (lo vas a cargar como variable de entorno, nunca en el repo).
2. Activá los intents privilegiados **SERVER MEMBERS** y **MESSAGE CONTENT**.
3. Invitá el bot con scopes `bot` **y** `applications.commands` (este último habilita los slash commands del Blueprint). Permisos mínimos sugeridos: View Channel, Send Messages, Read Message History, Manage Messages, Kick/Ban/Moderate Members, Manage Roles, Manage Guild, Embed Links. **Sin Administrator.**
4. En tu servidor, poné el rol del bot por encima de los roles a moderar/asignar.

## Opción A — Background Worker con Blueprint (recomendada)

El repo trae `render.yaml`. Desde Render: **New → Blueprint**, conectá el
repo `marcosba/discord-bot-general` y elegí la rama con el código
(`main` una vez mergeada la Etapa 2). Render va a:

- crear un **Worker** desde el `Dockerfile` del repo,
- pedirte `DISCORD_TOKEN` en el asistente (queda como env var secreta),
- aplicar las env vars `BOT_*` y el disco persistente declarados.

Esperá el primer build/deploy y revisá **Logs**: debería verse
`Conectado como …` y `Slash commands sincronizados …`. En Discord,
probá `!ping` y `/ping`.

### Equivalente manual (sin Blueprint)

**New → Background Worker → Build from Git repo** (o *Existing Docker image* si publicás la imagen):

| Ajuste | Valor |
|---|---|
| Name | `discord-bot-general` |
| Language / Runtime | Docker |
| Dockerfile Path | `./Dockerfile` |
| Docker Build Context | `.` |
| Branch | `main` |
| Plan / Region | el menor pago que ofrezca workers 24/7 / la región que prefieras |
| Persistent Disk (opcional) | nombre `discord-bot-data`, mount `/app/data`, 1 GB |

Y las variables de entorno de la tabla siguiente.

## Variables de entorno

| Variable | Valor | Notas |
|---|---|---|
| `DISCORD_TOKEN` | *(secreto)* | **Obligatoria.** Nunca la subas al repo. |
| `BOT_SLASH_COMMANDS` | `true` | Comandos `/`. Requiere el scope al invitar. |
| `BOT_AI_ENABLED` | `false` | Ponela en `true` **solo** con proveedor remoto configurado abajo. |
| `BOT_DATABASE_PATH` | `/app/data/bot.db` | Coincide con el mount del disco. |
| `BOT_LANGUAGE` | `es` | `es` \| `en` (plantillas y fallbacks). |
| `BOT_LOG_LEVEL` | `INFO` | `DEBUG` solo para diagnosticar. |
| `BOT_PREFIX` | *(opcional)* | Sobreescribe el prefijo `!` global. |
| `BOT_CONFIG` | *(opcional)* | Ruta a un `config.toml` alternativo. |
| `OPENAI_API_KEY` u otra | *(secreto, opcional)* | Solo si el proveedor remoto la referencia por `api_key_env`. |

Precedencia: **entorno > `config.toml` > defaults**. Sin `config.toml` el
bot usa defaults sensatos (prefijo `!`, todos los módulos, IA apagada).

## Persistencia (disco)

Por defecto Render usa un filesystem **efímero**: SQLite vive en
`/app/data/bot.db`, pero sin disco persistente **se borra en cada
deploy/reinicio** (se pierden warnings, recordatorios, settings y
contadores de uso). Con el disco del Blueprint (`/app/data`, 1 GB) todo
persiste. Backup: desde el dashboard del disco no hay descarga directa;
la práctica simple es bajarla con un job/tarea ocasional en el futuro —
hoy alcanza con saber que **un solo archivo** (`bot.db`) contiene todo.

> El disco del Blueprint requiere un plan compatible con discos; si tu
> plan no lo soporta, borrá el bloque `disk:` del `render.yaml` y aceptá
> el reinicio de estado en cada deploy.

## IA en Render: solo proveedores remotos

⚠️ **Ollama y LM Studio locales no sirven en Render**: `127.0.0.1` ahí es
el contenedor, no tu PC. Para IA en la nube usá un proveedor
**OpenAI-compatible remoto** (OpenAI, Groq, OpenRouter, etc.) configurado
por *Secret File*:

1. Dashboard del servicio → **Environment → Secret Files → Add Secret File**: nombre `config.toml`, contenido (ejemplo):

   ```toml
   [ai]
   enabled = true
   overall_timeout_seconds = 25

   [[ai.providers]]
   name = "remoto"
   type = "openai-compat"
   base_url = "https://api.openai.com/v1"
   model = "gpt-4o-mini"
   api_key_env = "OPENAI_API_KEY"
   timeout_seconds = 20
   tier = "medium"
   ```

   El bot lee automáticamente `/etc/secrets/config.toml` si no hay un
   `config.toml` en el proyecto.
2. Cargá `OPENAI_API_KEY` como env var secreta.
3. Poné `BOT_AI_ENABLED=true` (o dejá `enabled = true` en el TOML).

Con timeouts remotos conviene bajar `overall_timeout_seconds` (25–30 s)
para que Discord no deje respuestas colgando. El resto del diseño de
presupuestos/cuotas se aplica igual (ver `ARCHITECTURE.md` §4).

## Opción B — Web Service (con health check)

Con el plan adecuado funciona igual (mismo contenedor, mismo proceso):

```yaml
    type: web
    healthCheckPath: /health
```

Render inyecta `PORT`; el bot detecta esa variable y levanta un HTTP
mínimo en un hilo: `GET /health` → `{"ok": true, "uptime_s": …, "ai_enabled": …, "db_ok": …}`.
No expone nada sensible. En un Worker no hace falta nada de esto.

## Operación diaria

- **Logs:** pestaña *Logs* del servicio (stderr). El bot loguea conexión, sync de slash, degradaciones de IA y errores de handlers aislados.
- **Redeploy:** cada push a la rama desplegada reconstruye la imagen. Para forzar: *Manual Deploy → Deploy latest commit*.
- **Estado rápido:** en Discord, `!status` muestra uptime, IA/proveedores (con circuitos abiertos) y salud de la BD.
- **Secretos:** todo por env vars / secret files del dashboard. Si un token se filtra, resetealo en el portal de Discord y actualizá la env var.

## Solución de problemas

| Síntoma | Causa probable / arreglo |
|---|---|
| El proceso termina al instante | Revisá Logs: suele ser `DISCORD_TOKEN` ausente/inválido (exit code 2 con mensaje claro) |
| Conecta pero no responde a `!…` | Falta el intent **MESSAGE CONTENT** (o el rol del bot no puede leer el canal) |
| Los `/comandos` no aparecen | Falta el scope `applications.commands` al invitar; re-invitá y redesplegá. La sync por servidor puede tardar unos minutos la primera vez |
| Se pierden warnings/recordatorios | No hay disco persistente o `BOT_DATABASE_PATH` no apunta al mount (`/app/data`) |
| La IA “no responde” con Ollama | Esperado en Render: `127.0.0.1:11434` es el contenedor. Usá un proveedor remoto (arriba) o corré el bot local |
| `/health` no responde (Web) | Verificá `healthCheckPath: /health` y que Render asigne `PORT`; en Worker este endpoint no existe (es normal) |

## Resumen mínimo viable

1. Mergear el código a `main`.
2. Render → **New → Blueprint** → repo → cargar `DISCORD_TOKEN`.
3. Confirmar en Logs `Conectado como …` y probar `!ping` en Discord.
4. (Opcional) disco persistente + proveedor remoto por secret file.
