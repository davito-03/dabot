# Integración Nexo → Dabot

Fecha de la auditoría: 2026-10-11. Los dos bots siguen en producción. No se ha escrito en `/opt/dabot/data/dabot.db` ni en `/opt/nexo/data/nexo.db`.

## Estado

Dabot es el producto que debe quedar. Nexo sigue siendo quien escribe la economía real. El código nuevo está en el árbol de Dabot y no registra comandos mientras `NEXO_FEATURES` no valga `1`. La importación se probó sobre copias hechas con la API de backup de SQLite.

No hay repositorio git en `/opt/dabot` ni en `/opt/nexo`. La ficha web y `docs/MODULES.md` no describen el árbol actual.

La sección 13 es el estado vigente. Las secciones anteriores describen la auditoría y la importación de prueba, que se conservan. Donde una sección anterior dé una función por integrada, manda la matriz de la sección 13.

## 1. Auditoría de Dabot

Instalación: `/opt/dabot`. Base viva: `/opt/dabot/data/dabot.db` (`DATABASE_PATH`). Hay otra SQLite en `/opt/dabot/dabot.db` que no usa el contenedor.

Contenedores, ambos healthy el 2026-10-11:

- `dabot-bot`: Python 3.11.16, discord.py 2.7.1, `python main.py`. Healthcheck por `/tmp/bot_alive`.
- `dabot-api`: FastAPI 0.141.1, uvicorn en `127.0.0.1:8090`. Healthcheck `GET /healthz`.

Compose monta código, `data/`, plantillas, estáticos y `cookies.txt` de solo lectura. Secretos en `.env` y `/etc/dabot/dabot-secrets.env`. La API no publica el puerto fuera de localhost. Reinicio `always`.

Arranque real de `main.py`: carga todos los `cogs/*.py` excepto `tts`, `economy` y `roles`. `economy.py` choca con `eco.py`, que es la economía nexocoin ya portada. El 2026-10-10 el proceso entró como Dabot y sincronizó 17 servidores. No hubo fallos de carga. En logs aparece un error posterior de `/snipe` (`_MissingSentinel.to_dict`).

Cifras reales:

| Referencia | Documento | VPS |
| --- | --- | --- |
| Cogs | Ficha: 90 cargados. `MODULES.md`: 68 y sin música | 91 ficheros. 88 cargados. 3 en disco y saltados |
| Líneas Python | Ficha ~55k. Docs ~45k | 73 660 líneas fuera de `tests/` y de `__pycache__`. Los cogs suman 47 053 |
| Música | Ficha: sistema completo y ruta `/servers/{id}/music` | `cogs/music.py` (1 472 líneas) está cargado. El panel es la pestaña Música de `/dashboard`, con `/api/guilds/{id}/music/player` y `/music/command`. No existe esa ruta de página |
| Emisoras | Ficha: Lofi Girl, Synthwave, Chillhop Café, Pop Hits, Rock Clásico, Clásica y Estudio, EDM Gaming, Ambient Relax | Ocho emisoras distintas en `utils/music_core.py`: lofi (Zeno), chillhop, LOS40, LOS40 Urban, Rock Antenne, Nightride, Ibiza Global, Smooth Jazz |

Hay un tercer proceso, `dabot-dj` (`/opt/dabot-dj`), contenedor aparte de música. No sustituye al cog.

El panel sirve `/`, vía estáticos, y estas páginas: `/dashboard`, `/dashboard/admin`, `/servers`, `/niveles`, `/normas`, `/verify`, `/premium`, `/cuenta`, `/comunidad`, `/help`, `/privacy`, `/terms`, `/cookies`. OAuth, CSRF, economía, tickets, backups, anuncios y webhooks de Stripe, Sellix y Discord están en `dashboard_server.py`. `/healthz` vive en `webapp/routers/health.py`.

La base de producción ocupa 2 035 712 bytes más WAL, integridad `ok`, journal WAL, claves foráneas desactivadas, 150 tablas. Casi toda la economía nexocoin está a cero. Hay 1 fila en `economy` (servidor `999000111`, 50 000 de cartera y 10 000 de banco) y 4 movimientos. Es una cuenta de prueba, no una cuenta de Nexo. `guild_configs` tiene 22 filas. Sesiones web: 8.

## 2. Auditoría de Nexo

Instalación: `/opt/nexo`. Contenedor `nexo-bot`, Node v22.23.3, discord.js ^14.21.0, better-sqlite3 ^11.10.0. La ficha dice Node 22. El `package.json` pide `>=20`. El contenedor ejecuta 22. Arrancó el 2026-10-09. `stop_grace_period: 25s`. Volúmenes: `data/`, `backups/`, `assets/` de solo lectura.

Código: 85 615 líneas TypeScript, 78 comandos de primer nivel, 95 módulos, 10 eventos. El cliente se queda solo en `OFFICIAL_GUILD_ID` = `1394312233810395146` (`src/constants.ts` y `src/index.ts`). El `GUILD_ID` del `.env` es otro servidor, `1545491305763971213`. El código de entrada no usa esa variable para desplegar comandos: vacía los comandos globales y registra solo en el servidor oficial. Un `GuildCreate` de otro id llama a `guild.leave()`.

Al SIGTERM, `refundOpenTables()` devuelve las apuestas de ruleta, carreras, globo, jackpot y ruleta rusa que están en memoria, y después destruye el cliente. Esas mesas no están en SQLite.

Base: `/opt/nexo/data/nexo.db`, 21 827 584 bytes más WAL, integridad `ok`, 116 tablas. Copia coherente del 2026-10-11: 224 cuentas, 63 665 movimientos, 179 Pokémon, 335 entradas de Pokédex, 1 banda y 13 miembros, 18 propiedades, 46 posiciones de cartera, 48 jugadores de RPG, 17 de idle, 56 misiones, 79 tickets y 826 mensajes, 1 846 miembros, 16 926 mensajes archivados. `data/transcripts/` tiene 82 HTML. `backups/` pesa unos 225 MB. `assets/` pesa unos 7 MB.

El último movimiento de cada cuenta del servidor oficial coincide con su saldo. Las 2 cuentas del otro servidor no tienen movimientos. Hay 4 filas de `mission_progress` cuyo `mission_id` no existe; ya estaban en el origen.

`awardSecretAchievement` (`dist/modules/achievements/engine.js`) consulta una columna `id` que `user_achievements` no tiene. El 2026-10-09 el contenedor lo registró como `unhandledRejection`. No se ha tocado el proceso de Nexo.

## 3. Matriz funcional

Estados: investigada, implementada en Dabot, probada en copia, desplegada, bloqueada.

| Área | Nexo | Dabot hoy | Integración |
| --- | --- | --- | --- |
| Moderación `/mod`, warns, ban, kick, timeout | Sí | `moderation.py` cargado | Investigada. Se conservan los dos historiales. Los casos de Nexo van a la tabla nueva `cases` |
| AutoMod, anti-raid, anti-nuke, cuarentena | Sí, más simple | Cogs propios cargados | Investigada. No se unifican reglas distintas |
| Tickets y Neko | 79 tickets, memoria de IA | `tickets.py` con otro esquema | Probada en copia como `nexo_tickets`, `nexo_ticket_messages` y `ticket_ai_memory`. El runtime de Neko no está portado |
| Niveles | Tabla `levels`, 7 filas | `leveling.py` y `guild_levels` vacía | Probada en copia. No se ha convertido XP de un sistema al otro |
| Economía nexocoin | Motor completo y datos reales | `eco.py` y cogs satélite cargados, tablas vacías en producción | Datos probados en copia. El código de Dabot ya cubre trabajo, crimen, tienda, mercado, minería, propiedades, banda, policía, asalto, casino, lotería, cartas, títulos y logros |
| Bolsa, órdenes y futuros | `trading.ts` | `trading.py` tiene compra, venta, cartera y dividendos. No tiene futuros ni órdenes límite | Futuros, compra límite, cancelación, ejecución y liquidación implementados y probados. Comandos `/futuros` y `/orden` solo si `NEXO_FEATURES=1` |
| Pokémon | 179 ejemplares, 16 dueños | No existe | Equipo, Pokédex e intercambio atómico implementados. Captura, gimnasio, liga, raids y evolución por nivel no están portados |
| RPG, idle, misiones, matrimonios | Tablas con datos | `/rpg` de Dabot es una aventura de IA, no este RPG | Misiones (cobro único) y matrimonios (alta, baja, consulta) probados. RPG e idle solo están migrados como datos |
| Voz temporal | `temp_voices` vacía | `voice.py` cargado | Investigada |
| Música | No es de Nexo | Cog real, distinto de la ficha | Conservada. No se ha reescrito |
| Panel, OAuth, backups de Dabot | No aplica | En producción | No se ha modificado `dashboard_server.py` |
| Backup ZIP de Nexo | `modules/backup` | `server_backup.py` es otro formato | Investigada. No se ha fusionado el formato ZIP |
| Sorteos, encuestas, cumpleaños | Esquemas distintos | Cogs propios | Copiados a `nexo_giveaways`, `nexo_polls`, `nexo_birthdays` para no pisar las tablas de Dabot |

Comandos de Nexo que Dabot ya registra con otro cog o con el port existente: `asalto`, `automod`, `autoroles`, `backup` (el de Dabot no es el ZIP de Nexo), `ban`, `banda`, `cartas`, `casino`, `clear`, `comprar`, `config`, `crimen`, `eco`, `fun`, `galeria`, `help`, `kick`, `lock`, `logros`, `logs`, `loteria`, `mercado`, `mineria`, `mod`, `oferta`, `perfil`, `ping`, `policia`, `propiedad`, `rps`, `say`, `serverinfo`, `slowmode`, `snipe`, `subasta`, `ticket`, `tienda`, `timeout`, `titulos`, `trabajo`, `trading`, `trivia`, `voz`, `warn`.

Sin comando equivalente cargado: `ahorcado`, `apelar`, `boosts`, `branding`, `bump-racha`, `carta-secreta`, `conecta4`, `confesar`, `contador` (Dabot tiene un counting distinto), `cumple` como comando de Nexo, `duo`, `evento`, `frase`, `idle`, `imagen`, `impostor`, `invitaciones`, `masivo`, `matrimonio` (nuevo, apagado), `miembros`, `mision` (nuevo, apagado), `mochila`, `pasaporte`, `pokemon` (nuevo, apagado), `rep` como lo define Nexo, `rpg` de Nexo, `sanciones`, `sorteo` de Nexo, `tienda-digital`, `tresenraya`, `tribunal`, `futuros`.

## 4. Inventario de datos

Destino: la SQLite de Dabot, con tablas nuevas cuando el esquema no cabe.

Política:

- Se conserva `guild_id`. No se reasigna el histórico del servidor `1394312233810395146` al id del `.env`.
- No se suman saldos. La cuenta de prueba `999000111` sigue aparte.
- Una clave primaria repetida con otros valores no se pisa. Queda en `nexo_import_conflicts`.
- Una clave subrogada `id` repetida se inserta con un id nuevo y el mapa guarda la correspondencia. Así no se pierde un movimiento ni se borra el de Dabot.
- `asset_prices` es una cotización, no un saldo. Si el destino no tiene filas en `user_portfolio`, se adopta el libro de Nexo. En la copia, las 25 cotizaciones comunes diferían y no había carteras de Dabot: se actualizaron y se añadieron 31 activos.
- Tickets, mensajes de ticket, sorteos, encuestas, cumpleaños y logros de Nexo van a tablas `nexo_*` porque el tipo de los ids o las columnas no coinciden.

La herramienta niega escritura en:

- `/opt/dabot/data/dabot.db`
- `/opt/dabot/dabot.db`
- `/opt/nexo/data/nexo.db`
- cualquier copia de ficheros bajo `/opt/dabot` o `/opt/nexo`

## 5. Economía

Copia del 2026-10-11, sumas por servidor después de importar:

| Servidor | Cuentas | Cartera | Banco | Origen |
| --- | ---: | ---: | ---: | --- |
| `1394312233810395146` | 222 | 768 993 313 533 733 | 17 498 719 269 888 996 | Nexo, servidor oficial |
| `1545491305763971213` | 2 | 17 075 | 51 225 | Nexo, id del `.env`, sin movimientos |
| `999000111` | 1 | 50 000 | 10 000 | Fila previa de Dabot, no tocada |

La suma de cartera y de banco de los dos servidores de Nexo coincide con el snapshot. Los 63 665 movimientos de Nexo más los 4 de Dabot quedan en 63 669 filas. Hay 1 posición de futuros abierta con margen 100 000 y 4 órdenes pendientes cuyo bloqueo suma 5 464 556 962 025 616. Esos importes ya están descontados de las carteras; la importación no los vuelve a cobrar ni los reembolsa. `economy_redistributions` tiene la fila del rebalanceo único de Nexo. Hay que conservarla: si desaparece, el arranque de Nexo vuelve a retirar el 50 % del saldo del beneficiario de impuestos.

Dos cuentas del servidor oficial concentran más del 1 % del patrimonio neto. No se ha corregido. No hay regla en el código que autorice a recortarlas durante la migración.

En el snapshot, las 222 cuentas del servidor oficial coinciden con el último movimiento de su ledger. No hay conflicto de saldo entre una persona de Nexo y la fila de Dabot: son servidores distintos.

## 6. Herramienta

`scripts/nexo_migrate.py`

```bash
python3 scripts/nexo_migrate.py snapshot --src ORIGEN --dest COPIA
python3 scripts/nexo_migrate.py dry-run --source NEXO --dest DABOT --report dry.json
python3 scripts/nexo_migrate.py apply --source NEXO --dest DABOT --report apply.json \
  --files-from /opt/nexo/data/transcripts --files-to /ruta/fuera/de/opt
python3 scripts/nexo_migrate.py validate --source NEXO --dest DABOT --report validate.json
```

`snapshot` usa `Connection.backup` y no hace checkpoint del origen. `apply` es idempotente mediante `nexo_import_map`. La segunda pasada sobre la copia insertó 0 filas, saltó 92 159 y no abrió conflictos. `validate` comparó filas, cartera, banco, movimientos, delta neto y Pokémon por servidor: 0 diferencias. Integridad de la copia: `ok`. Pokémon sin dueño: 0. Miembros de banda sin banda: 0.

Ensayo, fuera de producción:

- Snapshot Nexo: `/root/nexo-work/nexo.snapshot.db` (21 827 584 bytes, sha256 `c22ea424…`).
- Snapshot Dabot: `/root/nexo-work/dabot.snapshot.db` (sha256 `523a7afc…`, comprobado intacto después del ensayo).
- Resultado: `/root/nexo-work/dabot.migrate.db`.
- Informes: `dry-run.json`, `apply.json`, `apply-2.json`, `validate.json`.
- 82 transcripciones copiadas a `/root/nexo-work/transcripts`.
- Restaurar el snapshot de Dabot devuelve la economía a 1 fila y elimina `user_pets`. Eso es el rollback de datos. Borrar los ficheros nuevos de código revierte el árbol; no deshace una base ya importada.

Producción, comprobada después del ensayo: economía de Dabot sigue en 1 fila, sin tabla `user_pets`. Nexo sigue legible. `dabot-bot` y `dabot-api` healthy. `nexo-bot` en ejecución.

## 7. Código añadido

No se ha cambiado `main.py`, `dashboard_server.py` ni los cogs que ya estaban cargados.

- `utils/nexo_ledger.py`: descuenta primero la cartera y luego el banco, y escribe `economy_transactions` en la misma transacción.
- `utils/nexo_futures.py`: órdenes límite, futuros, liquidación sin devolver el margen dos veces.
- `utils/nexo_pets.py`: intercambio con dueño condicional, Pokédex y las 20 evoluciones por intercambio. Catálogo de 649 especies en `configs/nexo_pokemon_catalog.json`.
- `utils/nexo_missions.py`: el cobro hace `UPDATE … WHERE claimed = 0`.
- `utils/nexo_social.py`: matrimonio en las dos direcciones, dentro de una transacción.
- `cogs/nexo_pokemon.py`, `cogs/nexo_market.py`, `cogs/nexo_social.py`: no llaman a `add_cog` si `NEXO_FEATURES` no es `1`. El import dentro del contenedor `dabot-bot` funciona.
- `tests/test_nexo_integration.py`: 9 pruebas, todas en verde (`python3 -m pytest -q tests/test_nexo_integration.py`).

Un intercambio real sobre una copia desechable de la base migrada movió dos Pokémon, dejó el total en 179 y no duplicó ids. Esa copia se borró.

## 8. Preparación posterior, sin corte

`NEXO_FEATURES` sigue apagado en los contenedores. No se ha reiniciado `dabot-bot`, `dabot-api` ni `nexo-bot`. La base viva de Dabot sigue con 1 fila de economía y sin `user_pets`.

Los comandos nuevos se registran solo en el servidor `1394312233810395146`. Discord admite 100 comandos globales. En el cargador aislado, con el flag encendido, el árbol global quedó en 103 nombres y los 12 grupos de Nexo fueron al árbol de ese servidor. Así cargaron los 92 cogs, incluidos `voice`, `welcome_cards` y `webhooks_mgr`. Con los grupos de Nexo también en global, esos tres cogs no llegaban a cargarse.

## 9. Matriz actualizada

Una fila está probada solo si el callback del comando o el motor que ese comando llama se ejecutó en esta fase y el resultado quedó en pytest o en el cargador. Tener la tabla migrada no cuenta.

| Función | Estado | Qué se ejecutó | Límite que sigue |
| --- | --- | --- | --- |
| Intercambio Pokémon | Probada en copia | Motor y dueños reales en una copia ya borrada | No es el flujo con botones de Nexo |
| Captura | Probada en aislado | `catch_wild` y `/pokemon capturar` | Sin la huida, las bayas ni el texto de safari completo |
| Evolución por nivel | Probada en aislado | `evolve_pet` y `/pokemon evolucionar` de Snubbull a Granbull | El mapa tiene 316 especies; el combate no reparte la EXP de Nexo antes de evolucionar |
| Gimnasio | Probada en aislado, combate reducido | `/pokemon gimnasio` contra Brock, premio 2 500 y cooldown | No están los entrenadores previos, el equipo de 6 ni el HUD. El combate usa PS y ataque del catálogo contra un líder calculado por su orden |
| Liga | Probada en aislado | `/pokemon liga` cobra 10 000 000 una vez | No se simulan los cuatro altos mandos ni se crea el rol de Discord. El original `awardChampionVictory` pagaba sin ese cerrojo |
| Incursión | Probada en aislado | `/pokemon incursion` y reparto único al caer el jefe | Sin Master Ball semanal ni el spawner aleatorio de 24 h |
| RPG de Nexo | Probada en aislado | `/nexo-rpg batalla` contra el slime, monedas 15–35 | No es `/rpg`: ese nombre es la aventura de IA de Dabot. Sin clanes, mazmorra ni sinergia con el idle |
| Idle | Probada en aislado | `/idle reclamar`, 75 monedas en una hora de piso 1, segundo cobro rechazado | Sin compañero Pokémon, sin forja y sin ascensión |
| Neko | Probada en aislado, sin red | Orden local → Groq ante un 429, `/neko memoria` | No llama a Ollama, Groq, Gemini ni al resto. No contesta dentro del ticket |
| Backup ZIP | Probada en aislado | `/copia crear` y restauración que no duplica casos | El ZIP recibe roles y canales ya extraídos. No lee Discord ni restaura canales |
| Conecta 4 y tres en raya | Motor de apuesta probado | Bloqueo y pago único del bote | No hay tablero ni turno a turno |
| Ahorcado | Probada en aislado | `/ahorcado cobrar` paga una vez | No hay partida de letras |
| Futuros, órdenes, misiones, matrimonio | Probados en la fase anterior y siguen verdes | Ver `tests/test_nexo_integration.py` | `/futuros` y `/orden` no son subcomandos de `/trading` |
| Cogs históricos de Dabot | Cargados en aislado | 92 extensiones, 0 fallos, 0 nombres duplicados | `tts`, `economy` y `roles` siguen sin cargarse, como en `main.py` |
| Panel | Probado contra una copia | `/healthz` 200, páginas públicas 200, `/dashboard` y `/cuenta` 307, economía sin sesión 401 | No se ha iniciado OAuth ni se ha escrito configuración |
| Corte de producción | No hecho | — | Esperando autorización |

## 10. Resultados de las pruebas

`python3 -m pytest -q tests/test_nexo_features.py tests/test_nexo_integration.py` → 22 passed.

Cubren captura y cooldown, evolución única, gimnasio, premio de liga con dos hilos, incursión, idle, RPG, failover de Neko, ZIP, apuesta, ahorcado, reembolso de mesa de casino dos veces, futuros, órdenes, migración idempotente y el rechazo a escribir las bases protegidas.

Cargador dentro de `dabot-bot`, con `NEXO_FEATURES=1` y `DATABASE_PATH=/tmp/isolated-dabot.db` (backup de solo lectura de la base viva):

- LOADED 92, FAILED 0.
- Duplicados de nombre: ninguno.
- Comandos de Nexo en el árbol global: ninguno.
- Comandos de Nexo en el servidor oficial: los 12 grupos.

Panel dentro de `dabot-api`, con `DATABASE_PATH=/tmp/panel-dabot.db`:

- `GET /healthz` → 200, `database: connected`.
- `/privacy`, `/terms`, `/cookies`, `/help`, `/premium` → 200.
- `/dashboard` y `/cuenta` → 307.
- `GET /api/guilds/1394312233810395146/economy` sin sesión → 401.

Después de esas ejecuciones la base de producción seguía en 1 fila de economía y sin `user_pets`. Los tres contenedores seguían en marcha. `dabot-bot` y `dabot-api` healthy.

## 11. Checklist de corte

No ejecutarlo hasta tener autorización explícita para las tres cosas: poner `NEXO_FEATURES=1` en producción, sustituir `dabot.db` y parar Nexo.

1. Confirmar que no hay mesas de casino anunciadas en el servidor. Las apuestas abiertas solo existen en la memoria de `nexo-bot`.
2. `docker stop nexo-bot`. Compose le da 25 s. Ese SIGTERM es el que reembolsa las mesas. No volver a arrancarlo en esta ventana.
3. `docker stop dabot-bot dabot-api`. Los dos escriben la misma SQLite.
4. Snapshot definitivo, no reutilizar `/root/nexo-work`:

```bash
python3 /opt/dabot/scripts/nexo_migrate.py snapshot \
  --src /opt/nexo/data/nexo.db --dest /root/nexo-cut/nexo.db
python3 /opt/dabot/scripts/nexo_migrate.py snapshot \
  --src /opt/dabot/data/dabot.db --dest /root/nexo-cut/dabot.before.db
cp -a /root/nexo-cut/dabot.before.db /root/nexo-cut/dabot.import.db
```

5. Simular y validar la copia:

```bash
python3 /opt/dabot/scripts/nexo_migrate.py dry-run \
  --source /root/nexo-cut/nexo.db --dest /root/nexo-cut/dabot.import.db
python3 /opt/dabot/scripts/nexo_migrate.py apply \
  --source /root/nexo-cut/nexo.db --dest /root/nexo-cut/dabot.import.db \
  --files-from /opt/nexo/data/transcripts --files-to /root/nexo-cut/transcripts
python3 /opt/dabot/scripts/nexo_migrate.py validate \
  --source /root/nexo-cut/nexo.db --dest /root/nexo-cut/dabot.import.db
```

`validate` tiene que imprimir `"ok": true`. Una segunda `apply` tiene que insertar 0 filas.

6. Sustituir la base solo si el paso anterior salió bien. Conservar el fichero anterior:

```bash
cp -a /opt/dabot/data/dabot.db /opt/dabot/data/dabot.db.before-nexo-cut
cp -a /opt/dabot/data/dabot.db-wal /opt/dabot/data/dabot.db-wal.before-nexo-cut
cp -a /opt/dabot/data/dabot.db-shm /opt/dabot/data/dabot.db-shm.before-nexo-cut
cp -a /root/nexo-cut/dabot.import.db /opt/dabot/data/dabot.db
rm -f /opt/dabot/data/dabot.db-wal /opt/dabot/data/dabot.db-shm
```

7. Añadir `NEXO_FEATURES=1` al entorno de `dabot-bot` y `dabot-api`. No añadirlo a Nexo.
8. `docker start dabot-api` y comprobar `GET http://127.0.0.1:8090/healthz`.
9. `docker start dabot-bot`. En el log tienen que aparecer los cogs de siempre y no tiene que haber `CommandLimitReached`.
10. Dejar `nexo-bot` parado. No borrar `/opt/nexo` ni `nexo.db`.
11. En Discord, en el servidor oficial, comprobar un saldo, un Pokémon, la banda y un ticket histórico. Esos comandos solo están desplegados en ese servidor; hace falta un sync de comandos de guild al arrancar.

Rollback de datos, con los dos contenedores de Dabot parados: copiar `dabot.db.before-nexo-cut` y sus `-wal`/`-shm` encima de `/opt/dabot/data/dabot.db` y quitar `NEXO_FEATURES`. Volver a arrancar Nexo solo si se decide deshacer también el reembolso de mesas ya hecho; ese reembolso no se revierte al restaurar la SQLite de Dabot.

## 12. Separación de economías

Los nexocoins no se convierten ni se suman a la cartera antigua de Dabot.

| Dominio | Tablas | Regla |
| --- | --- | --- |
| Nexocoin | `economy`, `economy_transactions`, carteras, propiedades, préstamos, bandas, Pokémon, futuros | Una fila por `(guild_id, user_id)`. El saldo del servidor oficial no se mezcla con el de ningún otro |
| Dabot legado | `users`, `guild_economy`, `guild_inventory` | No las lee ni las escribe el motor de nexocoin |
| Prueba de Dabot | `economy` del guild `999000111` | 50 000 / 10 000. Sigue ahí. Un comando de Nexo la rechaza |

`utils/nexo_domain.py` impide que un comando de nexocoin corra fuera de `1394312233810395146` y de `1545491305763971213`, salvo que el proceso de pruebas exporte `NEXO_ECONOMY_OPEN=1`. No hay puente que reenvíe comandos de un bot al otro. Está desactivado porque no existe.

La fila `economy_redistributions` del rebalanceo único viaja con la importación. Si se borra y Nexo arranca otra vez, repetiría el retiro del 50 %.

## 13. Estado vigente

Dabot no está invitado al servidor de Nexo. `NEXO_FEATURES` no está en el entorno de producción. El nombre global y el avatar de Dabot no se han tocado. En el servidor oficial, cuando se autorice el corte, el apodo de miembro puede ser `Nexo`. Ese apodo no cambia el perfil de los otros 16 servidores. El nombre de usuario y el avatar de la aplicación son globales: no se van a cambiar sin autorización.

### Branding

En `1394312233810395146`, `utils/nexo_brand.py` devuelve el nombre Nexo, el pie `Nexo · gatitos y caos`, el rosa `0xFF8FAB` y el dorado de economía `0xF4C430`. En cualquier otro guild devuelve Dabot, el pie `Dabot · dabot.davito.es` y el color `0x5865F2`.

Assets copiados a `/opt/dabot/assets/nexo/` desde `/opt/nexo/assets/`: `welcome.png`, `welcome.jpg`, `levelup.png`, `levelup.jpg`, `boost.jpg`, `boosts.png`, `Inter-Regular.ttf`, `Inter-Bold.ttf`. Las tarjetas de Nexo miden 1672×941 y usan Inter. No sustituyen `assets/card_background.jpg` ni `assets/font.ttf` de Dabot.

Los cogs económicos ya portados de Dabot (`eco.py`, `banda.py`, `casino.py` y el resto) siguen con su propio texto. El branding nuevo cubre la presentación que consultan los módulos de esta integración. No reescribe todos los embeds históricos de Dabot.

### Matriz

Estados: investigada, implementada, probada en aislado, validada con datos migrados, preparada para Discord, desplegada, pendiente.

| Función | Estado | Qué hay de verdad |
| --- | --- | --- |
| Cuentas, ledger, bandas, propiedades, cartera, futuros, órdenes | Validada con datos migrados | La copia de `/root/nexo-work/` conserva los saldos por guild. No está desplegada |
| Separación nexocoin / cartera legado | Probada en aislado | `require_nexocoin_guild` rechaza `999000111`. Las tablas no se solapan |
| Branding por servidor | Probada en aislado | Color, pie, assets y apodo propuesto. El perfil global no cambia |
| Captura, balls, bayas y huida | Probada en aislado | Tasas, Frambu, Latano, Pinia y la huida del original. Falta el texto de los tres balanceos |
| Evolución por nivel, piedra e intercambio | Probada en aislado | Mapa de 316 especies y 20 evoluciones por intercambio |
| Gimnasio con entrenadores y equipo | Probada en aislado | 24 líderes y sus dos entrenadores, fórmula de daño del original, premio y cooldown. Faltan las 3 curaciones del intento y el HUD |
| Liga | Probada en aislado el premio | Los cuatro altos mandos están en `configs/nexo_league.json`. El premio de 10 000 000 solo se paga si esas cuatro medallas existen. El combate seguido contra los cuatro y el rol de Discord no están unidos al comando |
| Incursión | Probada en aislado | Reparto único. Falta el spawner de 24 h y la Master Ball semanal |
| Intercambio, equipo, Pokédex | Probada en aislado. El intercambio también se probó sobre una copia migrada | 179 Pokémon, 16 dueños, sin duplicar ids |
| RPG de Nexo | Probada en aislado, parcial | Solo el slime y su rango de monedas. Sin clanes, mazmorra ni el resto de zonas. El comando es `/nexo-rpg` |
| Idle | Probada en aislado, parcial | Reclamo, bonus de compañero de lucha/acero/dragón, forja y ascensión desde el piso 20. Falta el jefe de piso y la patrulla |
| Neko | Probada en aislado, bloqueada la API | No habla si el ticket está reclamado o `ai_enabled` es 0. El failover está probado con dobles. No hay llamada real a un proveedor |
| Backup ZIP | Probada en aislado, parcial | Casos, niveles y una ficha de roles/canales que le entrega el llamador. No descarga Discord |
| Conecta 4 | Probada en aislado | Tablero 7×6 y victoria de cuatro. La apuesta se liquida aparte y una sola vez |
| Tres en raya | Pendiente el tablero | Solo existe la liquidación de la apuesta |
| Ahorcado | Parcial | El premio se cobra una vez. No hay ronda de letras |
| Invitaciones, tribunal, confesiones, cartas, eventos, pasaporte, mochila | Pendiente | Están en Nexo y no tienen cog equivalente |
| Panel, OAuth, cogs históricos | Probada en aislado la carga y el health | 92 cogs, 0 fallos, en una copia. OAuth no recorrido. No desplegado |
| Invitación de Dabot al servidor | Preparada para Discord, no ejecutada | El bot no está en el servidor. No se ha hecho `tree.sync()` |

### Permisos que habrá que dar al entrar

Salen de `src/constants.ts` y están copiados en `configs/nexo_community.json`. No se han comprobado contra Discord porque Dabot no está en el servidor.

| Función | Permiso | Dónde | Qué importar |
| --- | --- | --- | --- |
| Ver y escribir | View Channel, Send Messages, Embed Links, Attach Files, Read Message History | Canales de juego y tickets | Los ids del JSON |
| Moderación | Moderate Members, Kick, Ban, Manage Messages | Canales de staff | Rol staff `1394313808960557128` |
| Liga y bandas | Manage Roles | El rol que cree el bot debe quedar por debajo del suyo | No crear el rol campeón hasta el corte |
| Tickets | Manage Channels | Categoría de pedidos `1547011237559402526` | Categorías de Nexo |
| Voz | Connect, Speak, Move Members, Manage Channels | Hubs de voz | VoiceMaster de Dabot, no el de Nexo, hasta portarlo |
| Logs | Send Messages en el canal de cada tipo | Transacciones `1551201402888523836`, apelaciones `1546249635243229246` | Asignar al entrar |
| Verificación | Manage Roles | Canal `1545122878452928582`, roles verificado y no verificado | No pisar Double Counter sin revisarlo |
| Pokémon, asaltos, trading, bumps, misiones | Send Messages, Embed Links | Canales dedicados del JSON | No hace falta un permiso extra |

No se conceden Administrator. Manage Roles y Manage Channels son los dos permisos altos, y solo sirven para el rol de campeón, los roles de banda y los canales de ticket.

### Pruebas de esta fase

`python3 -m pytest -q tests/test_nexo_features.py tests/test_nexo_integration.py` → 25 passed.

Incluyen el rechazo del guild de prueba, el branding distinto, el silencio de Neko tras el claim, el tablero de Conecta 4, los gimnasios con sus equipos, el premio de liga solo con las cuatro medallas, las bayas y el resto de la fase anterior.

No se ha sincronizado ningún comando con Discord. No se ha invitado al bot. La base viva sigue intacta.

### Cómo invitar a Dabot, cuando se autorice

1. En el portal de Discord, el bot de Dabot necesita los intents que ya usa `main.py` y el permiso de aplicaciones `applications.commands`.
2. La invitación debe pedir los permisos de la tabla, no Administrator.
3. El enlace se usa solo en `1394312233810395146`.
4. Al entrar, `NEXO_FEATURES=1` ya tiene que estar activo y Nexo parado. Si entra antes, verá el servidor sin registrar todavía sus comandos de guild.
5. El arranque debe ejecutar el sync de comandos de ese guild, no un sync global.
6. Poner el apodo del miembro a `Nexo`. No cambiar el nombre de la aplicación.
7. Comprobar, sin mover dinero de usuarios reales, que un saldo de solo lectura coincide con la base, que un Pokémon sigue con su dueño y que un ticket histórico abre su transcripción.
8. Revisar que el bot ve los canales del JSON. Si un id ya no existe, se anota. No se inventa otro.

### Corte

Sigue el checklist de la sección 11, con este orden adicional: Nexo recibe SIGTERM y se queda parado, luego se paran los escritores de Dabot, luego el snapshot nuevo, luego `dry-run` / `apply` / `validate`, y solo entonces se sustituye la base, se pone `NEXO_FEATURES=1`, se arranca la API, se arranca el bot y se invita.

### Rollback

1. Parar `dabot-bot` y `dabot-api`.
2. Quitar `NEXO_FEATURES`.
3. Restaurar `dabot.db.before-nexo-cut` junto con su `-wal` y su `-shm`.
4. Arrancar Dabot. Los nexocoins de la copia quedan fuera. Los usuarios no los ven en Dabot.
5. Volver a arrancar Nexo solo si su `nexo.db` no se ha tocado. Sigue siendo la original. La fila de `economy_redistributions` tiene que seguir dentro, o el arranque repetirá el rebalanceo.
6. El reembolso de mesas que Nexo haya hecho al apagarse ya está en `nexo.db`. Restaurar Dabot no lo deshace. No hay que reembolsar otra vez.
7. Las operaciones hechas en Dabot después del corte no están en Nexo. Si se vuelve atrás, hay que listarlas desde `economy_transactions` de la base que se retira y decidir una a una. No hay un reenvío automático.
8. Quitar a Dabot del servidor, o quitarle el apodo `Nexo`, es manual. El nombre global no habrá cambiado.

### Lo que no está terminado

Safari sin el relato de los tres balanceos. Gimnasio sin las tres curaciones. Liga sin el combate encadenado de los cuatro altos mandos ni el rol. Incursión sin spawner. RPG de Nexo reducido al primer monstruo. Idle sin jefe de piso ni patrulla. Neko sin proveedor real. ZIP sin leer Discord. Tres en raya y ahorcado sin partida completa. Invitaciones, tribunal, confesiones, cartas secretas, eventos, pasaporte y mochila sin portar. Ningún comando se ha publicado en Discord.

## 14. Auditoría final previa al corte

Fecha de esta lectura: 2026-10-11. No se ha parado ni reiniciado ningún contenedor. No se ha escrito en las bases vivas. No se ha invitado al bot ni se ha sincronizado Discord.

**Veredicto: NO LISTO PARA CORTE.**

### Lo que se ha comprobado ahora

- `dabot-bot` y `dabot-api` siguen healthy. `nexo-bot` sigue en ejecución desde el 2026-10-09. No tienen healthcheck.
- `NEXO_FEATURES` y `NEXO_ECONOMY_OPEN` no están definidos en `dabot-bot` ni en `dabot-api`. `DATABASE_PATH` apunta a `/app/data/dabot.db`.
- Lectura inmutable de las bases vivas: Dabot tiene 1 fila en `economy`, 0 en `users`, 0 en `guild_economy` y no tiene `user_pets` ni `economy_redistributions`. Nexo tiene 224 cuentas, 179 Pokémon, 1 futuro abierto, 4 órdenes pendientes y la fila `rebalance_beneficiary_50pct_1394312233810395146`.
- `python3 -m pytest -q tests/test_nexo_features.py tests/test_nexo_integration.py` ha terminado en esta auditoría con 25 passed. Esas pruebas usan ficheros temporales. Después, la base viva de Dabot seguía en 1 fila y sin `user_pets`.
- Watchtower tiene `WATCHTOWER_LABEL_ENABLE=false` y programa `0 0 4 * * *`. Dabot no lleva la etiqueta que lo excluye. A las 04:00 Watchtower puede recrear contenedores sin esa etiqueta.

### Economía: la separación no está en todo el servidor

`require_nexocoin_guild` solo se llama desde captura, gimnasio, liga, incursión, idle y el combate del RPG nuevo. No se llama desde `cogs/eco.py`, `utils/economy_db.py`, `utils/nexo_futures.py`, `utils/nexo_pets.py`, `utils/nexo_missions.py` ni `utils/nexo_minigames.py`.

`/eco`, las bandas, el casino y el trading ya cargados escriben la tabla `economy` de cualquier servidor en el que esté el bot. No rechazan `999000111`. El rechazo de ese guild existe en la función de dominio y en su test, no en el cog que la comunidad usaría.

No hay un proceso que copie comandos de Nexo a Dabot. `utils/nexo_ledger.py` no escribe `users` ni `guild_economy`. La importación copia filas; no vuelve a cobrar una orden ni un margen. Eso se ve en `scripts/nexo_migrate.py`, que no llama al ledger.

El rebalanceo del 50 % sigue protegido dentro de Nexo: si el id ya existe, `ensureBeneficiaryBalanceEqualityRebalance` vuelve sin descontar. Dabot no ejecuta esa función. La fila está en `nexo.db`, no en la base viva de Dabot, que todavía no ha recibido la migración.

### Corte y rollback: no están ensayados como dice el procedimiento

Parar Nexo con SIGTERM ejecuta `refundOpenTables()` y eso escribe en `nexo.db` antes de salir. Las mesas están en memoria. Al terminar, el mapa se vacía. Un segundo arranque no ve esas apuestas y no las devuelve otra vez. Si el proceso muere a mitad del reembolso, lo ya escrito permanece y lo que faltaba no se reintenta. No hay una marca persistente de «esta apuesta ya se devolvió».

`on_ready` solo hace `bot.tree.sync()` global. No hay `sync` del servidor `1394312233810395146`. Los comandos nuevos se añaden con `guild=` y el sync global no los publica. Con el código actual, invitar a Dabot no mostraría `/pokemon`, `/futuros` ni el resto.

`restart: always` no vuelve a levantar un contenedor tras un `docker stop` explícito. Watchtower sí puede recrearlo a las 04:00. La ventana no debe cruzar esa hora, o Watchtower tiene que estar parado. Eso no está en el checklist de la sección 11.

El rollback documentado que copia `dabot.db` junto con `-wal` y `-shm` no se ha ensayado. Esos tres ficheros solo son válidos si se tomaron juntos, con los escritores ya parados, y se restauran juntos. Mezclar un WAL con un `.db` de otra generación puede dejar la base ilegible o sin los últimos commits. La copia segura es un único fichero hecho con la API de backup, y al restaurarlo hay que borrar el WAL y el SHM nuevos, no reponer los viejos. El ensayo antiguo de `/root/nexo-work/` no se ha repetido en esta auditoría y no cubre ese trio.

Lo que se escriba en Dabot después del corte no vuelve a Nexo al restaurar la base anterior. Hay que extraerlo a mano de `economy_transactions` de la base que se retira.

### Identidad y Discord

`for_guild("1394312233810395146")` devuelve Nexo, el pie `Nexo · gatitos y caos`, `0xFF8FAB` y `0xF4C430`. Otro guild recibe Dabot y `0x5865F2`. Ningún cog llama a `for_guild`. Los mensajes de los cogs nuevos son texto plano. Los embeds de `eco.py` no usan esa paleta. El branding está en una función, no en la experiencia.

Los assets de Nexo están en `/opt/dabot/assets/nexo/` y no sustituyen los de Dabot. El nombre global y el avatar no se han modificado. El apodo `Nexo` sería solo el nick del miembro en ese servidor. No se ha comprobado en Discord.

No hay una invitación con `Administrator` en el código de esta integración. Varios cogs antiguos usan `default_permissions(administrator=True)` como requisito del usuario que invoca el comando, no como permiso del bot. `Manage Roles` y `Manage Channels` siguen haciendo falta para bandas, el rol de campeón y los canales de ticket. Los ids de `configs/nexo_community.json` salen de `constants.ts`. No se han contrastado con el servidor.

Intents reales de `main.py`: `message_content`, `members`, `presences`, `moderation`, `voice_states`, `invites`, `webhooks`, `auto_moderation_configuration`, `auto_moderation_execution`. No se ha comprobado que el portal de Discord los tenga concedidos.

### Funciones pendientes

| Hueco | Clase | Por qué |
| --- | --- | --- |
| Sync de comandos solo global; los de Nexo no se publicarían | A | Sin eso, la sustitución no enseña los comandos nuevos |
| `/eco` y el resto de cogs ya cargados no aplican `require_nexocoin_guild` | A | El aislamiento del guild de prueba y del dominio no está en el camino que mueve el dinero |
| Reembolso de mesas solo en memoria, sin marca durable | A | Un SIGKILL a mitad del apagado pierde apuestas y no se puede repetir con seguridad |
| Watchtower a las 04:00 con Dabot sin etiqueta de exclusión | A | Puede volver a crear el contenedor durante el reemplazo de la base |
| Rollback por trio WAL no ensayado y fácil de mezclar | A | Un WAL ajeno no es una restauración |
| Branding no aplicado a los mensajes | B | La comunidad vería el texto actual de Dabot |
| Liga sin combate de los cuatro y sin rol; las medallas no las otorga ningún comando | B | El premio existe, pero no hay forma honesta de ganarlo |
| Gimnasio sin las tres curaciones | B | El equipo y los entrenadores sí están. La curación cambia el resultado |
| Incursión sin spawner de 24 h ni Master Ball semanal | B | No nacerán incursiones nuevas |
| RPG limitado al slime | B | No es el RPG de Nexo. No borra datos |
| Idle sin jefe de piso ni patrulla | B | Reclamo, forja y ascensión no cubren el bucle |
| Neko sin API real | B | No puede atender tickets. Los históricos no se pierden por dejarlo así |
| ZIP sin leer Discord | B | No restaura canales ni roles |
| Tres en raya y ahorcado sin partida | C | La apuesta del primero y el premio del segundo no duplican; el juego no está |
| Invitaciones, tribunal, confesiones, cartas, eventos, pasaporte, mochila | C | No mueven el patrimonio principal. Pueden llegar después si el corte no promete esas órdenes |

### Correcciones antes de pedir autorización

1. Publicar los comandos de Nexo con `tree.sync` solo para `1394312233810395146`, y comprobar que el sync global no supera 100 comandos.
2. Hacer que todo descuento o abono de `economy` pase por `require_nexocoin_guild`, incluido `eco.py`.
3. Sustituir el rollback del trio WAL por un fichero único de la API de backup.
4. Parar Watchtower durante la ventana, o excluir `dabot-bot`, `dabot-api` y `nexo-bot`.
5. Confirmar que no hay mesas abiertas antes del SIGTERM.
6. Aplicar `for_guild` a los embeds del servidor oficial.
7. Unir el combate de los cuatro altos mandos a la concesión de sus medallas.

Hasta que 1–5 estén hechas y revisadas, el corte no está en condiciones de autorizarse.
