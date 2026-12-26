# Arquitectura — Bot modular de Discord

Documento de diseño. El `README.md` tiene la guía de instalación/uso;
este archivo explica el *porqué* de cada decisión, los límites conocidos
y cómo extender el sistema.

## 1. Principios

1. **Determinista primero, IA después.** Permisos, moderación, roles,
   comandos, registros, cuotas, reintentos y automatizaciones son lógica
   en código. Funcionan con la IA apagada, caída o devolviendo basura.
2. **La IA es un accesorio intercambiable.** Atrás de una interfaz
   (`AIProvider`). Si todos los proveedores fallan, el bot responde con
   *fallbacks* deterministas (FAQ por palabras clave, resumen extractivo,
   mensajes de estado) en vez de romperse.
3. **La IA nunca ejecuta acciones.** No hay *tool calling* del que dependa
   una acción crítica: la salida del modelo se trata como texto no
   confiable (se sanea, se recorta y se le quitan menciones masivas y
   falsos comandos). Una acción solo ocurre si un comando determinista
   la disparó y las verificaciones de permisos/h-versión pasaron en código.
4. **Adaptarse al modelo, no al revés.** Cada proveedor declara (o se le
   configura) su capacidad: ventana de contexto, máximo de salida, nivel
   de calidad/velocidad. El *presupuesto de tokens* se calcula desde esa
   capacidad: con un modelo local de 2B/4k de contexto el prompt es corto
   y la salida está fuertemente acotada; con uno grande se aprovecha.
5. **Pocas dependencias, bajo consumo.** Una sola dependencia externa
   (`discord.py`, solo para hablar con Discord). Persistencia en SQLite
   (stdlib), configuración en TOML (stdlib), HTTP de proveedores con
   `urllib` en *threads* (`asyncio.to_thread`). El núcleo completo se
   importa y testea sin Discord, sin red y sin IA.
6. **Fallar cerrado y visible.** Ante duda de permisos: denegar. Ante
   error de IA: fallback + registro en auditoría. Ante error de un
   módulo/hook: se aísla, se registra y el resto sigue.

## 2. Capas

```
┌────────────────────────────────────────────────────────────────┐
│ discord_adapter/   (único lugar que importa `discord`)         │
│  client.py     eventos → Engine; acciones reales (kick/ban/…)  │
│  mappers.py    Member/Message de discord.py → snapshots puros  │
├────────────────────────────────────────────────────────────────┤
│ modules/           funcionalidades activables por configuración │
│  core_admin · moderation · roles · utility · welcome ·         │
│  audit · ai_chat · tickets                                     │
├────────────────────────────────────────────────────────────────┤
│ core/              lógica determinista, testeable sin Discord   │
│  engine.py       flujo por mensaje (automod → comandos → IA)   │
│  router.py       registro y despacho de comandos con prefijo   │
│  permissions.py  chequeos en código (nunca en prompt)          │
│  cooldowns.py    límites por usuario/comando/canal             │
│  classifier.py   normalización + intención + entidades         │
│  chunking.py     división segura para Discord (2000) y entrada │
│  formatting.py   saneamiento de salidas (IA y usuario)         │
│  templates.py    textos es/en (fallbacks, estados, ayuda)      │
├──────────────────────────────┬─────────────────────────────────┤
│ ai/                          │ storage/                        │
│  provider.py  interfaz+caps  │  database.py  SQLite/WAL/migr.  │
│  providers.py Ollama,        │  repositories.py settings,      │
│               OpenAI-compat, │  warnings, reminders, usage,    │
│               Null, Mock     │  audit                          │
│  chain.py  fallback+retry+   │                                 │
│            circuit-breaker   │                                 │
│  budget.py tokens/contexto   │                                 │
│  prompts.py plantillas cortas│                                 │
│  service.py orquestación IA  │                                 │
│  transport.py urllib async   │                                 │
└──────────────────────────────┴─────────────────────────────────┘
```

El adaptador es fino a propósito: traduce eventos de Discord a
*dataclasses* puras (`IncomingMessage`, `MemberSnapshot`) y ejecuta las
acciones que el núcleo pide a través del protocolo `BotActions`.
Todo lo demás es Python estándar y se prueba con `unittest` sin token.

### Flujo de un mensaje (`core/engine.py`)

1. Se ignora el propio bot y, según config, otros bots.
2. **Hooks deterministas** (módulos como moderación automática): palabras
   prohibidas, spam de menciones/repetición. Si un hook borra el mensaje,
   el flujo se detiene. Ningún hook usa IA para castigar.
3. **Comando** (prefijo del servidor o mención al bot): el router
   verifica permiso → cooldown → ejecuta el handler. Sin IA de por medio.
4. **Mención/respuesta al bot o canal de IA**: se clasifica el mensaje
   (intención, idioma probable, entidades) y se deriva a `AIService`.
   Si la IA está apagada o falla todo, responde el fallback determinista
   (FAQ / resumen extractivo / aviso de estado).
5. Todo queda en el registro de auditoría cuando es relevante
   (moderación, cambios de config, degradación de IA).

## 3. Módulos (funcionalidades)

Cada módulo es una clase que registra comandos y/o hooks en el router.
Se activan por nombre en `config.toml` (`modules = [...]`); apagar uno
no toca el núcleo. Agregar uno nuevo = nueva clase + una línea en el
registro (`bot/modules/__init__.py`), ver §9.

| Módulo | Qué hace | Sin IA |
|---|---|---|
| `core_admin` | `ping`, `help`, `status`, `set`/`unset` de configuración por servidor (claves con esquema validado) | ✅ |
| `moderation` | `warn`/`warnings`/`clearwarn`, `kick`, `ban`, `unban`, `timeout`, `clear`; automoderación determinista configurable | ✅ |
| `roles` | `iam`/`uniam`: roles auto-asignables según lista del servidor. `rrole`/`rroles`: roles por reacción persistidos | ✅ |
| `utility` | `userinfo`, `serverinfo`, `avatar`, `roll`, `poll`/`pollclose`, `remind` (persistentes) | ✅ |
| `welcome` | Mensaje de bienvenida/despedida configurable por servidor | ✅ |
| `audit` | Copia borrados/ediciones/entradas/salidas al canal de registro | ✅ |
| `tickets` | `ticket`/`tickets`: canal privado por usuario (uno abierto a la vez), cierre con registro | ✅ |
| `ai_chat` | `chat`/`ask`, respuesta al mencionar al bot, `summarize`, `explain` sobre el mensaje respondido | degrada a texto |

## 4. Subsistema de IA

### 4.1 Interfaz agnóstica (`ai/provider.py`)

```python
class AIProvider(Protocol):
    name: str
    capabilities: ModelCapabilities      # contexto, salida máx., nivel…
    async def chat(req: ChatRequest) -> ChatResponse: ...
    async def health() -> HealthStatus: ...
```

Tipos: `ollama` (nativo `/api/chat`), `openai-compat`
(`/v1/chat/completions`: LM Studio, llama.cpp server, vLLM, OpenAI,
Groq, OpenRouter, etc.), `mock` (respuestas deterministas para pruebas
y demos), `none`. La clave de API se lee de la variable de entorno
nombrada en `api_key_env`, nunca se guarda en el TOML ni se registra.

### 4.2 Capacidades y perfiles

`ModelCapabilities(context_tokens, max_output_tokens, tier, supports_json_mode)`
con niveles `tiny < small < medium < large`. Si no se configura, se usa
un valor **conservador según el tipo** (local desconocido = 4096/256) y,
para Ollama, se intenta afinar con `/api/show`. En `config.toml` cada
proveedor puede declarar su capacidad exacta: es la fuente de verdad.

### 4.3 Presupuesto de tokens (`ai/budget.py`) — entrada y salida

- Estimación sin dependencias: ~3 caracteres/token (conservador para
  español; sobreestimar es seguro). Sin `tiktoken`.
- `presupuesto = contexto − salida_reservada − sistema − margen(10%)`.
- Salida reservada por nivel: tiny 192, small 384, medium 768, large 1536
  (acotado además por `max_output_tokens` del modelo y por el límite
  global de config). El `max_tokens` se impone **en la API**, no se le
  pide al modelo que se porte bien.
- El historial se arma podando lo más viejo primero; los mensajes
  viejos se truncan por nivel (tiny 300 car., small 600…). El mensaje
  actual y el *system prompt* mínimo nunca se truncan salvo caso extremo.
- Textos enormes (resumir/pegar un log): fragmentación en trozos dentro
  del presupuesto; si ni así entra, se trunca con aviso o se usa el
  resumen extractivo determinista.
- Historial por canal en memoria, acotado (mensajes y caracteres), sin
  persistir conversaciones con IA.

### 4.4 Prompts (`ai/prompts.py`)

Plantillas cortas y fijas. El límite de longitud de salida se deriva del
presupuesto (palabras máx. por nivel) y se enuncia en una línea. Nada de
instrucciones críticas en el prompt: permisos/acciones no se delegan.
Sin *few-shot* grande: en modelos tiny/small cada ejemplo compite con el
contexto; solo se inyectan micro-ejemplos si la config lo pide.

### 4.5 Cadena de proveedores, reintentos y *circuit breaker* (`ai/chain.py`)

- Orden de `[[ai.providers]]`. Límite global de tiempo
  (`overall_timeout_seconds`) que ningún reintento puede exceder.
- Reintentos solo ante fallos transitorios (429/5xx/red/timeout):
  máx. 1-2 por proveedor, *backoff* exponencial con jitter respetando
  `Retry-After`. Errores 4xx de auth/validación no se reintentan: se
  pasa al siguiente proveedor.
- *Circuit breaker* por proveedor: tras N fallos seguidos se lo salta
  durante un enfriamiento; luego una sonda de prueba.
- Cuotas deterministas **antes** de llamar: cooldown por usuario y
  presupuesto diario de tokens estimados por usuario/servidor en SQLite.
  Aunque el modelo «prometa» responder corto, el límite lo impone el código.
- Si todo falla: `AIService.degraded_response()` → fallback determinista.

### 4.6 Salida no confiable (`core/formatting.py`)

Post-procesado obligatorio de todo texto del modelo: recorte al máximo
de salida (en borde de oración), neutralización de `@everyone`/`@here`/
menciones a roles, y de falsos comandos al inicio de línea. El envío
además respeta el límite de 2000 caracteres de Discord con
`chunking.split_discord_message()` (conserva bloques de código).

## 5. Seguridad

- Token y claves solo por entorno; redacción en logs/repr (`config.redact`).
- SQL siempre parametrizado. Nunca `eval`/`exec` sobre texto de usuario o IA.
- Permisos verificados en código en el router **y** re-verificados en el
  adaptador al ejecutar la acción (defensa en profundidad), incluidos
  jerarquía de roles bot/actor sobre el objetivo.
- Configuración por servidor: solo claves de una lista blanca con tipo
  y validación (`GUILD_SETTING_SCHEMA`); `!set` exige `manage_guild`.
- La salida de IA no puede mencionar en masa ni disparar comandos; el
  contenido de usuario se escapa al citarlo en mensajes del bot.
- Auditoría de acciones de moderación y cambios de configuración.

## 6. Persistencia (SQLite, `storage/`)

Un archivo, WAL, migraciones por `PRAGMA user_version`. Tablas:
`guild_settings`, `warnings`, `reminders`, `ai_usage`, `audit_log`, `reaction_roles`, `tickets`, `polls` + `poll_votes` (esquema v2; migraciones incrementales).
Sin ORM: consultas parametrizadas en repositorios pequeños y tipados.
SQLite basta para un bot de servidor único/comunidad; mover a Postgres
sería cambiar solo `database.py` (los repositorios no exponen SQL fuera).

## 7. Limitaciones detectadas → soluciones aplicadas

| Limitación | Solución en este diseño |
|---|---|
| Modelos locales tiny/lentos devuelven texto largo, sin JSON o se cuelgan | Capacidades declaradas + presupuestos por nivel; salida acotada en la API; nada de *tool calling*; timeouts por proveedor + plazo global; resumen extractivo local como red |
| `context_window` real desconocido (Ollama/LM Studio) | Defaults conservadores por tipo + descubrimiento best-effort (`/api/show`) + override explícito en TOML; margen de seguridad del 10% |
| La IA «obedece mal» instrucciones críticas | No se le delegan: permisos, moderación, cuotas y formato se fuerzan en código; su salida se sanea |
| Un proveedor caído rompe el chat | Cadena ordenada + reintentos acotados + circuit-breaker + proveedor `none` final que degrada a fallback, nunca a excepción |
| Costo/latencia con modelos remotos | Cuotas por usuario/servidor, cooldowns, historial podado, prompts cortos, `max_tokens` duro |
| Tokens de entrada desperdiciados | Estimación previa y poda por prioridad; historial acotado por canal; sin reenviar documentos enteros si no caben |
| Depuración sin token de Discord | Núcleo desacoplado del adaptador: `unittest` completo sin red; modo `--doctor` para validar config/DB/proveedores |

### Límites conocidos (v1, honestos)

- Un solo proceso/servidor (SQLite). Guilds múltiples funcionan;
  *sharding* queda fuera (sobredimensionar sería complejidad prematura).
- Sin panel web (Etapa 3): estado y auditoría se consultan por `!status` y la BD.
- Sin *streaming* de respuestas (simplifica y baja overhead; es un
  flag de roadmap por proveedor).
- Detección de idioma e intención por heurísticas (reglas), suficiente
  para enrutar/priorizar; no pretende ser NLP.
- Slash commands sincronizados por servidor al arrancar: si el bot entra
  a un servidor nuevo, aparecen tras el siguiente arranque/sync.

## 8. Configuración

`config.toml` (ver `config.example.toml`, todo comentado) + entorno:

- `DISCORD_TOKEN` — obligatorio salvo `--doctor`.
- Claves de proveedores: `api_key_env = "NOMBRE_VARIABLE"`.
- Por servidor: `!set <clave> <valor>` / `!unset <clave>` (validado).

## 9. Extender (nuevo módulo)

1. Clase `Module` en `bot/modules/<nuevo>.py` con `name` y
   `register(router, ctx)` usando los helpers `command()`/`hook()`.
2. Handler: `async def h(ctx: CommandContext)` →
   `await ctx.reply(...)`, `ctx.actions.*`, `ctx.db.*`, `ctx.audit(...)`.
3. Registrar en `bot/modules/__init__.py` y agregar el nombre a
   `modules` en `config.toml`. Sin tocar núcleo ni adaptador.
4. Tests con *fakes* (ver `tests/`): el núcleo no necesita Discord.

## 10. Roadmap por etapas

- **Etapa 2 (completada):** slash commands (35) como adaptador fino sobre
  el mismo router (`Engine.invoke_command` captura respuestas y el adaptador
  las mapea a interacciones); roles por reacción persistidos; tickets con
  canales/estado en SQLite; encuestas migradas de memoria a SQLite.
- **Etapa 3:** *streaming* opcional por proveedor; resúmenes locales
  mejores (extractivo ponderado); panel web mínimo de estado/auditoría.
- **Etapa 4 (solo si hace falta):** Postgres + Redis/processos
  separados, sharding. Hoy sería complejidad prematura.

## 11. Decisiones tecnológicas (resumen)

| Pieza | Elección | Motivo |
|---|---|---|
| Lenguaje | Python ≥3.11 | TOML/`asyncio` stdlib, ecosistema Discord |
| Discord | `discord.py` 2.x (solo adaptador) | Estándar, mantenible; el núcleo no depende de él |
| HTTP a proveedores | `urllib` + `asyncio.to_thread` | Cero deps nuevas; `discord.py` ya trae stack async para Discord |
| Persistencia | SQLite (stdlib, WAL) | 1 archivo, backup trivial, suficiente a esta escala |
| Config | TOML (stdlib) + env | Legible, tipado básico, secretos fuera del repo |
| Tests | `unittest` (stdlib) | Cero instalación para CI local; corren offline |
